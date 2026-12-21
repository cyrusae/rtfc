"""The Discord side, with stand-ins for Discord's objects. These pin the logic
in gateway.py; whether Discord itself behaves as assumed is checked by running
against it (README, "Status")."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace

import discord
import httpx2 as httpx
import pytest

from rtfc.custom_id import encode
from rtfc.gateway import Gateway, _card_embed, _embed, _owner_mark
from rtfc.messenger import MessageNotFound
from rtfc.render import Footer

from .conftest import APPROVER, BELT_CHANNEL, STRANGER
from .test_taps import HASH

BOT_ID = 1


def card(caller="belt", request_id="req-42", aside="> agent text", author=BOT_ID, extra=()):
    embed = _embed(
        aside, Footer("pending", "`#9c1e0000`"), _owner_mark(caller, request_id), "pending"
    )
    return SimpleNamespace(id=7001, author=SimpleNamespace(id=author), embeds=[*extra, embed])


def run(config, handler, body):
    """Build a Gateway whose calls to callers go to `handler`, and run `body(gateway)`."""

    async def main():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            gateway = Gateway(config, http)
            gateway._connection.user = SimpleNamespace(id=BOT_ID)
            try:
                return await body(gateway)
            finally:
                await gateway.http.close()

    return asyncio.run(main())


class Interaction:
    type = discord.InteractionType.component
    channel_id = BELT_CHANNEL
    created_at = datetime(2026, 12, 18, 15, 58, tzinfo=UTC)

    def __init__(self, message, user_id=APPROVER, action="resume"):
        self.message = message
        self.user = SimpleNamespace(id=user_id, display_name="cyrus")
        self.data = {"custom_id": encode("belt", "req-42", HASH, action)}
        self.calls = []
        self.response = SimpleNamespace(
            defer=self._record("defer"), send_message=self._record("refuse")
        )
        self.edit_original_response = self._record("edit")

    def _record(self, name):
        async def call(*args, **kwargs):
            self.calls.append((name, args, kwargs))

        return call


def test_a_tap_keeps_the_agent_text_and_shows_the_callers_answer(config) -> None:
    answer = {"status": "resumed", "tone": "good", "buttons": []}
    interaction = Interaction(card())
    run(config, lambda r: httpx.Response(200, json=answer), lambda g: g.on_interaction(interaction))

    (defer, edit) = interaction.calls
    assert defer[0] == "defer"  # acknowledged before the caller was asked
    embed = edit[2]["embed"]
    assert embed.description == "> agent text"
    assert embed.fields[0].name == "resumed" and "tapped by cyrus" in embed.fields[0].value
    assert embed.colour.value == 0x23A55A
    assert embed.footer.text == "belt · req-42"
    assert edit[2]["view"] is None  # an empty list from the caller removes the buttons


def test_a_non_approvers_tap_is_refused_privately_and_nothing_is_forwarded(config) -> None:
    forwarded = []
    interaction = Interaction(card(), user_id=STRANGER)

    def caller(request):
        forwarded.append(request)
        return httpx.Response(200, json={"status": "approved"})

    run(config, caller, lambda g: g.on_interaction(interaction))
    ((name, _, kwargs),) = interaction.calls
    assert name == "refuse" and kwargs == {"ephemeral": True}
    assert forwarded == []


def test_only_the_callers_own_cards_can_be_edited(config) -> None:
    def fetching(message):
        async def fetch_message(_):
            return message

        return lambda channel_id, **_: SimpleNamespace(fetch_message=fetch_message)

    async def own(gateway, message, caller):
        gateway.get_partial_messageable = fetching(message)
        return await gateway._own_card(BELT_CHANNEL, 7001, caller)

    def ok(request):
        return httpx.Response(200)

    _, mark = run(config, ok, lambda g: own(g, card(), "belt"))
    assert mark == "belt · req-42"
    for message, caller in [
        (card(), "homelab-gate"),  # another caller's card
        (card(caller="belt-2"), "belt"),  # a caller whose name merely starts the same
        (card(author=999), "belt"),  # not posted by the bot at all
        (SimpleNamespace(id=1, author=SimpleNamespace(id=BOT_ID), embeds=[]), "belt"),
    ]:
        with pytest.raises(MessageNotFound):
            run(config, ok, lambda g, m=message, c=caller: own(g, m, c))


def test_the_bots_embed_is_found_even_behind_a_link_preview() -> None:
    preview = discord.Embed.from_dict(
        {"type": "link", "description": "not ours", "footer": {"text": "Some Site · news"}}
    )
    assert _card_embed(card(extra=[preview])).description == "> agent text"


def test_a_thread_is_started_only_when_there_is_none(config) -> None:
    for exists in (True, False):
        sent, started = [], []

        async def send(text, exists=exists, sent=sent, started=started):
            if not exists and not started:
                raise discord.NotFound(SimpleNamespace(status=404, reason="Not Found"), "no thread")
            sent.append(text)

        async def start(channel_id, message_id, started=started, **kwargs):
            started.append((channel_id, message_id, kwargs["name"]))

        async def body(gateway, send=send, start=start):
            gateway.get_partial_messageable = lambda *a, **k: SimpleNamespace(send=send)
            gateway.http.start_thread_with_message = start
            return await gateway._send_in_thread(BELT_CHANNEL, 7001, "req-42", ["one", "two"])

        assert run(config, lambda r: httpx.Response(200), body) == "7001"
        assert sent == ["one", "two"]
        assert started == ([] if exists else [(BELT_CHANNEL, 7001, "req-42 details")])


def test_a_retried_card_that_has_its_thread_does_not_get_it_twice(config) -> None:
    for has_thread in (False, True):
        sent, threaded = [], []
        existing = SimpleNamespace(id=7001, flags=SimpleNamespace(has_thread=has_thread))

        async def send(sent=sent, existing=existing, **kwargs):
            sent.append(kwargs)
            return existing  # what Discord returns, new or deduplicated

        async def in_thread(channel_id, message_id, request_id, messages, threaded=threaded):
            threaded.append(messages)
            return str(message_id)

        async def body(gateway, send=send, in_thread=in_thread):
            gateway.get_partial_messageable = lambda *a, **k: SimpleNamespace(send=send)
            gateway._send_in_thread = in_thread
            return await gateway.post(
                BELT_CHANNEL,
                caller="belt",
                request_id="req-42",
                content="body",
                nonce="n" * 25,
                reply_to=None,
                mention=[APPROVER],
                aside=None,
                footer=Footer("pending", "`#9c1e0000`"),
                tone="pending",
                buttons=[],
                overflow=["full text"],
            )

        posted = run(config, lambda r: httpx.Response(200), body)
        assert posted.thread_id == "7001"
        assert threaded == ([] if has_thread else [["full text"]])
        assert sent[0]["nonce"] == "n" * 25
        assert sent[0]["allowed_mentions"].replied_user is False
