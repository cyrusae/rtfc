import asyncio
import json
from datetime import UTC, datetime

import httpx2 as httpx

from rtfc.custom_id import encode
from rtfc.taps import AcceptedTap, Refusal, check_tap, forward_tap

from .conftest import APPROVER, BELT_CHANNEL, STRANGER

HASH = "9c1e" + "0" * 60
CUSTOM_ID = encode("belt", "req-42", HASH, "resume")


def forward(config, handler):
    tap = check_tap(config, CUSTOM_ID, BELT_CHANNEL, APPROVER)
    assert isinstance(tap, AcceptedTap)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            return await forward_tap(
                http,
                tap,
                user_id=APPROVER,
                user_name="cyrus",
                tapped_at=datetime(2026, 12, 18, 16, 0, tzinfo=UTC),
                channel_id=BELT_CHANNEL,
                message_id=7001,
            )

    return asyncio.run(run())


def test_only_a_channels_approvers_count(config) -> None:
    assert isinstance(check_tap(config, CUSTOM_ID, BELT_CHANNEL, STRANGER), Refusal)


def test_a_card_outside_its_callers_channel_is_refused(config) -> None:
    assert isinstance(check_tap(config, CUSTOM_ID, 555, APPROVER), Refusal)


def test_foreign_and_unknown_caller_buttons_are_refused(config) -> None:
    assert isinstance(check_tap(config, "something-else", BELT_CHANNEL, APPROVER), Refusal)
    unknown = encode("ghost", "req-1", HASH, "deny")
    assert isinstance(check_tap(config, unknown, BELT_CHANNEL, APPROVER), Refusal)


def test_tap_is_forwarded_and_the_callers_answer_becomes_the_footer(config) -> None:
    seen = {}

    def caller(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"status": "resumed", "buttons": []})

    edit = forward(config, caller)
    assert seen["auth"] == "Bearer tap-token"
    assert seen["body"]["request_id"] == "req-42"
    assert seen["body"]["action"] == "resume"
    assert HASH.startswith(seen["body"]["hash_prefix"])
    assert seen["body"]["user_id"] == str(APPROVER)
    assert edit.footer.status == "resumed"
    assert "tapped by cyrus" in edit.footer.text
    assert edit.buttons == []


def test_caller_can_keep_a_standing_button(config) -> None:
    def caller(request: httpx.Request) -> httpx.Response:
        outcome = {"status": "approved", "buttons": [{"action": "pause_all", "label": "Pause all"}]}
        return httpx.Response(200, json=outcome)

    (button,) = forward(config, caller).buttons
    assert button.custom_id == encode("belt", "req-42", HASH, "pause_all")


def test_if_the_caller_is_down_the_card_says_so_and_keeps_its_buttons(config) -> None:
    def caller(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    edit = forward(config, caller)
    assert edit.footer.status == "tap not delivered"
    assert "approved" not in edit.footer.text
    assert edit.buttons is None


def test_a_malformed_answer_counts_as_not_delivered(config) -> None:
    edit = forward(config, lambda request: httpx.Response(200, json={"ok": True}))
    assert edit.footer.status == "tap not delivered" and edit.buttons is None


def test_an_undelivered_tap_is_shown_as_a_warning_and_a_delivered_one_as_the_caller_says(
    config,
) -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    assert forward(config, down).tone == "warn"
    answer = {"status": "approved", "tone": "good", "buttons": []}
    assert forward(config, lambda request: httpx.Response(200, json=answer)).tone == "good"
