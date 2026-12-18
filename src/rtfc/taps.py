"""What happens when someone taps a button. No Discord types in here.

Two steps, because Discord wants an acknowledgement within about three seconds:
check_tap is instant and decides whether the tap counts at all; forward_tap
tells the caller and returns what the card's footer should say next.
"""

import logging
from dataclasses import dataclass
from datetime import datetime

import httpx2 as httpx
from pydantic import ValidationError

from .config import Caller, Config
from .contract import Outcome, Tap
from .custom_id import ButtonRef, decode
from .messenger import ButtonSpec, button_specs
from .render import render_footer

log = logging.getLogger(__name__)

TAP_TIMEOUT_SECONDS = 10.0


@dataclass(frozen=True)
class Refusal:
    """Shown only to the person who tapped. The card does not change."""

    message: str


@dataclass(frozen=True)
class AcceptedTap:
    caller: Caller
    ref: ButtonRef


@dataclass(frozen=True)
class FooterEdit:
    footer: str
    buttons: list[ButtonSpec] | None  # None keeps the buttons as they are


def check_tap(
    config: Config, custom_id: str, channel_id: int, user_id: int
) -> AcceptedTap | Refusal:
    ref = decode(custom_id)
    if ref is None:
        return Refusal("This button is not one of mine.")
    caller = config.callers.get(ref.caller)
    if caller is None or caller.tap_url is None:
        return Refusal(f"`{ref.caller}` is not set up to receive taps.")
    if channel_id != config.channel_for(caller):
        return Refusal(f"This is not the channel `{caller.name}` is linked to.")
    if not config.may_approve(channel_id, user_id):
        return Refusal("You are not an approver in this channel.")
    return AcceptedTap(caller, ref)


async def forward_tap(
    http: httpx.AsyncClient,
    tap: AcceptedTap,
    *,
    user_id: int,
    user_name: str,
    tapped_at: datetime,
    channel_id: int,
    message_id: int,
) -> FooterEdit:
    ref, caller = tap.ref, tap.caller
    body = Tap(
        caller=caller.name,
        request_id=ref.request_id,
        hash_prefix=ref.hash_prefix,
        action=ref.action,
        user_id=str(user_id),
        user_name=user_name,
        tapped_at=tapped_at,
        channel_id=str(channel_id),
        message_id=str(message_id),
    )
    try:
        response = await http.post(
            caller.tap_url,
            json=body.model_dump(mode="json"),
            headers={"Authorization": f"Bearer {caller.tap_token}"},
            timeout=TAP_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        outcome = Outcome.model_validate(response.json())
    except (httpx.HTTPError, ValidationError, ValueError) as error:
        # The card must never claim a decision the caller has not confirmed.
        log.warning("tap on %s/%s not delivered: %r", caller.name, ref.request_id, error)
        footer = render_footer(
            "tap not delivered",
            ref.hash_prefix,
            detail=f"⚠ {user_name}'s tap did not reach `{caller.name}`. Nothing has changed; "
            "tapping again is safe.",
        )
        return FooterEdit(footer, None)

    footer = render_footer(
        outcome.status,
        ref.hash_prefix,
        detail=outcome.detail,
        expires_at=outcome.expires_at,
        tapped_by=user_name,
        tapped_at=tapped_at,
    )
    buttons = (
        None
        if outcome.buttons is None
        # hash_prefix is already a prefix, so re-encoding it is a no-op.
        else button_specs(caller.name, ref.request_id, ref.hash_prefix, outcome.buttons)
    )
    return FooterEdit(footer, buttons)
