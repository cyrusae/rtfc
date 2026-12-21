"""The HTTP side: what callers talk to. Cluster-internal only.

One process holds both this API and the Discord gateway connection. The gateway
connects outward and needs no public endpoint, so the human-approval channel
stays off the internet-facing surface.
"""

import asyncio
import hashlib
import json
import logging
import os
import signal
import time
from contextlib import asynccontextmanager
from importlib.metadata import version
from typing import Annotated

import httpx2 as httpx
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from . import config as config_module
from . import telemetry
from .config import Caller, Config
from .contract import (
    Ask,
    Card,
    Notice,
    Posted,
    Preview,
    StatusUpdate,
    ThreadPost,
    ThreadPosted,
)
from .custom_id import hash_prefix
from .messenger import MessageNotFound, Messenger, button_specs
from .render import (
    ASIDE_LIMIT,
    MESSAGE_LIMIT,
    CardTooLong,
    render_card,
    render_footer,
    render_thread,
)

log = logging.getLogger(__name__)

UNKNOWN_NOTICE_COOLDOWN_SECONDS = 60.0
NONCE_CHARS = 25  # Discord's limit


def _gateway_stopped(task: asyncio.Task) -> None:
    """discord.py reconnects by itself after network trouble, so the gateway task
    only ends on shutdown or on something a retry will not fix (a bad token, an
    intent the application lacks). Say so and stop the process: a crash-looping
    pod is visible, and a bot that is up but can never ask is not."""
    if task.cancelled():
        return
    if error := task.exception():
        log.error("Discord gateway stopped for good; shutting down", exc_info=error)
        os.kill(os.getpid(), signal.SIGTERM)


def create_app(config: Config | None = None, messenger: Messenger | None = None) -> FastAPI:
    """With no arguments (how uvicorn calls it), loads RTFC_CONFIG and connects to
    Discord with DISCORD_TOKEN. Tests pass a config and a fake messenger."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        telemetry.setup_logging()
        app.state.config = config or config_module.load(os.environ["RTFC_CONFIG"])
        gateway_task = None
        async with httpx.AsyncClient() as http:
            if messenger is not None:
                app.state.messenger = messenger
            else:
                from .gateway import Gateway  # imported here so tests need no discord.py setup

                gateway = Gateway(app.state.config, http)
                gateway_task = asyncio.create_task(gateway.start(os.environ["DISCORD_TOKEN"]))
                gateway_task.add_done_callback(_gateway_stopped)
                app.state.messenger = gateway
            telemetry.watch_gateway(app.state.messenger.ready)
            try:
                yield
            finally:
                if gateway_task is not None:
                    await app.state.messenger.close()
                    gateway_task.cancel()

    app = FastAPI(title="rtfc", version=version("rtfc"), lifespan=lifespan)
    app.state.last_unknown_notice = float("-inf")
    bearer = HTTPBearer(auto_error=False)

    async def caller(
        request: Request,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> Caller:
        cfg: Config = request.app.state.config
        found = cfg.caller_for_token(credentials.credentials) if credentials else None
        if found is None:
            telemetry.AUTH_REJECTED.add(1)
            telemetry.fail("unknown credential")
            log.warning("rejected a request to %s: unknown credential", request.url.path)
            # An unknown credential is rejected, and the fallback channel gets a plain
            # notice with no buttons. Throttled so a retry loop cannot flood the channel.
            now = time.monotonic()
            if now - app.state.last_unknown_notice >= UNKNOWN_NOTICE_COOLDOWN_SECONDS:
                app.state.last_unknown_notice = now
                source = request.client.host if request.client else "unknown address"
                # The path is whatever the stranger sent; keep it short and inside its code span.
                path = request.url.path[:80].replace("`", "'")
                try:
                    await request.app.state.messenger.post_plain(
                        cfg.fallback_channel,
                        f"⚠ Rejected a request to `{path}` from {source}: "
                        "unknown credential. Nothing was posted on its behalf.",
                    )
                except Exception:
                    log.exception("could not post the unknown-credential notice")
            raise HTTPException(401, "unknown credential")
        telemetry.annotate(caller=found.name)
        return found

    AuthedCaller = Annotated[Caller, Depends(caller)]

    async def post_card(request: Request, who: Caller, card: Card, status: str) -> Posted:
        cfg: Config = request.app.state.config
        kind = "ask" if isinstance(card, Ask) else "notice"
        telemetry.annotate(
            kind=kind, request_id=card.request_id, hash_prefix=hash_prefix(card.content_hash)
        )

        # An ask needs a tap, so it pings the people who can give one. Notices do not.
        channel = cfg.channel_for(who)
        mention = cfg.approvers_in(channel) if kind == "ask" else []

        def count(outcome: str) -> None:
            telemetry.CARDS.add(1, {"caller": who.name, "kind": kind, "outcome": outcome})

        try:
            rendered = render_card(card, who.name, mention)
        except CardTooLong as error:
            count("too_long")
            raise HTTPException(422, str(error)) from error
        buttons = getattr(card, "buttons", [])
        # The same card from the same caller gets the same nonce, which is what
        # lets Discord recognise a retry. Anything the person would see differs it.
        seen = [who.name, kind, card.request_id, card.content_hash, status, card.reply_to]
        seen += [rendered.content, rendered.aside, *rendered.overflow]
        seen += [f"{b.action}|{b.label}|{b.style}" for b in buttons]
        nonce = hashlib.sha256(json.dumps(seen).encode()).hexdigest()[:NONCE_CHARS]
        try:
            posted = await request.app.state.messenger.post(
                channel,
                caller=who.name,
                request_id=card.request_id,
                content=rendered.content,
                nonce=nonce,
                reply_to=int(card.reply_to) if card.reply_to else None,
                mention=mention,
                aside=rendered.aside,
                footer=render_footer(
                    status, hash_prefix(card.content_hash), expires_at=card.expires_at
                ),
                tone="pending" if kind == "ask" else card.tone,
                buttons=button_specs(who.name, card.request_id, card.content_hash, buttons),
                overflow=rendered.overflow,
            )
        except MessageNotFound as error:
            count("reply_not_found")
            raise HTTPException(404, "reply_to is not one of this caller's cards here") from error
        except Exception:
            count("discord_error")
            raise
        count("posted")
        telemetry.annotate(message_id=posted.message_id, overflowed=bool(rendered.overflow))
        telemetry.record(
            "card_posted",
            f"posted {kind} {who.name}/{card.request_id} as message {posted.message_id}",
            caller=who.name,
            kind=kind,
            request_id=card.request_id,
            content_hash=card.content_hash,
            channel_id=posted.channel_id,
            message_id=posted.message_id,
            thread_id=posted.thread_id,
            status=status,
            content=rendered.content,
            aside=rendered.aside,
            overflow=rendered.overflow,
            buttons=[f"{b.action}: {b.label}" for b in buttons],
        )
        return posted

    def preview(request: Request, who: Caller, card: Card) -> Preview:
        cfg: Config = request.app.state.config
        mention = cfg.approvers_in(cfg.channel_for(who)) if isinstance(card, Ask) else []
        try:
            rendered = render_card(card, who.name, mention)
        except CardTooLong as error:
            raise HTTPException(422, str(error)) from error
        return Preview(
            content=rendered.content,
            aside=rendered.aside,
            thread=rendered.overflow,
            body_chars=len(rendered.content),
            body_limit=MESSAGE_LIMIT,
            aside_chars=len(rendered.aside or ""),
            aside_limit=ASIDE_LIMIT,
        )

    @app.post("/v1/asks/preview")
    def preview_ask(request: Request, who: AuthedCaller, ask: Ask) -> Preview:
        """What this ask would look like and how long it is. Posts nothing."""
        return preview(request, who, ask)

    @app.post("/v1/notices/preview")
    def preview_notice(request: Request, who: AuthedCaller, notice: Notice) -> Preview:
        """What this notice would look like and how long it is. Posts nothing."""
        return preview(request, who, notice)

    @app.post("/v1/asks", status_code=201)
    async def post_ask(request: Request, who: AuthedCaller, ask: Ask) -> Posted:
        """Post a card with buttons. The decision arrives later at the caller's tap_url."""
        if who.tap_url is None:
            raise HTTPException(409, f"caller {who.name!r} has no tap_url, so it cannot ask")
        return await post_card(request, who, ask, "pending")

    @app.post("/v1/notices", status_code=201)
    async def post_notice(request: Request, who: AuthedCaller, notice: Notice) -> Posted:
        """Post a card with no buttons."""
        return await post_card(request, who, notice, notice.status)

    @app.put("/v1/messages/{message_id}/status", status_code=204)
    async def put_status(
        request: Request, who: AuthedCaller, message_id: int, update: StatusUpdate
    ) -> Response:
        """Change a card's footer for a reason other than a tap: superseded,
        cancelled, expired. A caller can only edit its own cards."""
        telemetry.annotate(
            request_id=update.request_id, message_id=str(message_id), status=update.status
        )

        def count(outcome: str) -> None:
            telemetry.STATUS_UPDATES.add(1, {"caller": who.name, "outcome": outcome})

        try:
            await request.app.state.messenger.edit(
                int(update.channel_id),
                message_id,
                caller=who.name,
                footer=render_footer(
                    update.status,
                    hash_prefix(update.content_hash),
                    detail=update.detail,
                    expires_at=update.expires_at,
                ),
                tone=update.tone,
                buttons=None
                if update.buttons is None
                else button_specs(who.name, update.request_id, update.content_hash, update.buttons),
            )
        except MessageNotFound as error:
            count("not_found")
            raise HTTPException(404, "no such card for this caller") from error
        except Exception:
            count("discord_error")
            raise
        count("updated")
        telemetry.record(
            "status_updated",
            f"{who.name}/{update.request_id} is now {update.status!r}",
            caller=who.name,
            request_id=update.request_id,
            content_hash=update.content_hash,
            channel_id=update.channel_id,
            message_id=str(message_id),
            status=update.status,
            detail=update.detail,
            buttons=None
            if update.buttons is None
            else [f"{b.action}: {b.label}" for b in update.buttons] or "removed",
        )
        return Response(status_code=204)

    @app.post("/v1/messages/{message_id}/thread", status_code=201)
    async def post_thread(
        request: Request, who: AuthedCaller, message_id: int, post: ThreadPost
    ) -> ThreadPosted:
        """Add text to a card's thread, creating the thread if there is none. The
        card itself does not change. A caller can only add to its own cards."""
        telemetry.annotate(message_id=str(message_id))

        def count(outcome: str) -> None:
            telemetry.THREAD_POSTS.add(1, {"caller": who.name, "outcome": outcome})

        messages = render_thread(post.sections)
        try:
            thread_id = await request.app.state.messenger.append_thread(
                int(post.channel_id), message_id, caller=who.name, messages=messages
            )
        except MessageNotFound as error:
            count("not_found")
            raise HTTPException(404, "no such card for this caller") from error
        except Exception:
            count("discord_error")
            raise
        count("posted")
        telemetry.record(
            "thread_posted",
            f"{who.name} added {len(messages)} message(s) under card {message_id}",
            caller=who.name,
            channel_id=post.channel_id,
            message_id=str(message_id),
            thread_id=thread_id,
            content=messages,
        )
        return ThreadPosted(thread_id=thread_id)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        """Liveness: the process is up."""
        return {"status": "ok"}

    @app.get("/readyz")
    def readyz(request: Request, response: Response) -> dict[str, str]:
        """Readiness: the Discord gateway is connected, so cards can be posted."""
        if request.app.state.messenger.ready():
            return {"status": "ok"}
        response.status_code = 503
        return {"status": "discord gateway not connected"}

    return app
