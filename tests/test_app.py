import pytest
from fastapi.testclient import TestClient

from rtfc.app import create_app
from rtfc.custom_id import decode

from .conftest import APPROVER, BELT_CHANNEL, FALLBACK_CHANNEL

BELT = {"Authorization": "Bearer belt-token"}


@pytest.fixture
def client(config, messenger):
    with TestClient(create_app(config, messenger)) as client:
        yield client


def test_ask_is_posted_to_the_callers_channel_with_routable_buttons(client, messenger, ask) -> None:
    response = client.post("/v1/asks", json=ask, headers=BELT)
    assert response.status_code == 201
    assert response.json()["message_id"] == "7001"
    (post,) = messenger.posts
    assert post["channel_id"] == BELT_CHANNEL
    assert post["footer"].status == "pending"
    ref = decode(post["buttons"][0].custom_id)
    assert (ref.caller, ref.request_id, ref.action) == ("belt", "req-42", "approve_once")
    assert ask["content_hash"].startswith(ref.hash_prefix)


def test_caller_without_a_channel_goes_to_the_fallback(client, messenger, ask) -> None:
    client.post("/v1/asks", json=ask, headers={"Authorization": "Bearer gate-token"})
    assert messenger.posts[0]["channel_id"] == FALLBACK_CHANNEL


def test_unknown_credential_is_rejected_with_one_buttonless_notice(client, messenger, ask) -> None:
    for _ in range(3):
        response = client.post("/v1/asks", json=ask, headers={"Authorization": "Bearer who"})
        assert response.status_code == 401
    assert messenger.posts == []
    assert len(messenger.plain) == 1  # throttled
    assert messenger.plain[0][0] == FALLBACK_CHANNEL


def test_an_ask_needs_a_why(client, ask) -> None:
    ask["why"] = []
    assert client.post("/v1/asks", json=ask, headers=BELT).status_code == 422


def test_a_caller_that_cannot_receive_taps_cannot_ask(client, ask) -> None:
    quiet = {"Authorization": "Bearer quiet-token"}
    assert client.post("/v1/asks", json=ask, headers=quiet).status_code == 409


def test_notice_has_no_buttons(client, messenger, ask) -> None:
    notice = {k: v for k, v in ask.items() if k not in ("buttons", "why")} | {"status": "cancelled"}
    assert client.post("/v1/notices", json=notice, headers=BELT).status_code == 201
    assert messenger.posts[0]["buttons"] == []
    assert messenger.posts[0]["footer"].status == "cancelled"


def test_status_update_edits_the_footer_and_can_remove_buttons(client, messenger, ask) -> None:
    update = {
        "channel_id": str(BELT_CHANNEL),
        "request_id": ask["request_id"],
        "content_hash": ask["content_hash"],
        "status": "superseded",
        "buttons": [],
    }
    assert client.put("/v1/messages/7001/status", json=update, headers=BELT).status_code == 204
    (edit,) = messenger.edits
    assert (edit["message_id"], edit["caller"], edit["buttons"]) == (7001, "belt", [])
    assert edit["footer"].status == "superseded"


def test_readyz_follows_the_gateway(client, messenger) -> None:
    assert client.get("/readyz").status_code == 200
    messenger.is_ready = False
    assert client.get("/readyz").status_code == 503
    assert client.get("/healthz").status_code == 200


def test_thread_post_is_labelled_and_ordered_like_a_card(client, messenger) -> None:
    post = {
        "channel_id": str(BELT_CHANNEL),
        "sections": [
            {"provenance": "fresh", "text": "I think the provider is recovering."},
            {"provenance": "computed", "title": "Lot 7", "text": "$0.04, 12 requests"},
        ],
    }
    response = client.post("/v1/messages/7001/thread", json=post, headers=BELT)
    assert response.status_code == 201
    assert response.json() == {"thread_id": "7001"}
    (added,) = messenger.threads
    assert (added["message_id"], added["caller"]) == (7001, "belt")
    first, second = added["messages"]
    assert first == "**Lot 7**\n> $0.04, 12 requests"
    assert second == "*agent-written*\n> I think the provider is recovering."


def test_thread_post_needs_at_least_one_section(client) -> None:
    post = {"channel_id": str(BELT_CHANNEL), "sections": []}
    assert client.post("/v1/messages/7001/thread", json=post, headers=BELT).status_code == 422


def test_buttons_are_green_then_red_then_the_rest_whatever_the_caller_sent(
    client, messenger, ask
) -> None:
    ask["buttons"] = [
        {"action": "keep", "label": "Keep paused"},
        {"action": "freeze", "label": "Deny and freeze", "style": "danger"},
        {"action": "more", "label": "Details", "style": "primary"},
        {"action": "deny", "label": "Deny", "style": "danger"},
        {"action": "go", "label": "Approve once", "style": "success"},
    ]
    client.post("/v1/asks", json=ask, headers=BELT)
    labels = [button.label for button in messenger.posts[-1]["buttons"]]
    # Within a colour the caller's order is kept.
    assert labels == ["Approve once", "Deny and freeze", "Deny", "Keep paused", "Details"]


def test_footer_colour_is_pending_for_an_ask_and_the_callers_choice_after(
    client, messenger, ask
) -> None:
    client.post("/v1/asks", json=ask, headers=BELT)
    assert messenger.posts[-1]["tone"] == "pending"
    update = {
        "channel_id": str(BELT_CHANNEL),
        "request_id": "req-42",
        "content_hash": ask["content_hash"],
        "status": "cancelled",
        "tone": "bad",
    }
    client.put("/v1/messages/7001/status", json=update, headers=BELT)
    assert messenger.edits[-1]["tone"] == "bad"


def test_an_ask_pings_the_channels_approvers_and_a_notice_pings_nobody(
    client, messenger, ask
) -> None:
    client.post("/v1/asks", json=ask, headers=BELT)
    post = messenger.posts[-1]
    assert post["mention"] == [APPROVER]
    assert post["content"].split("\n")[0].endswith(f"via `belt` · <@{APPROVER}>")

    ask["title"] = "<@999> @everyone"  # a caller cannot add pings of its own
    client.post("/v1/asks", json=ask, headers=BELT)
    assert messenger.posts[-1]["mention"] == [APPROVER]
    assert "\\<@999\\>" in messenger.posts[-1]["content"]

    notice = {k: v for k, v in ask.items() if k not in ("why", "buttons")}
    client.post("/v1/notices", json=notice, headers=BELT)
    post = messenger.posts[-1]
    assert post["mention"] == [] and post["content"].split("\n")[0].endswith("via `belt`")


def test_the_same_card_gets_the_same_nonce_and_a_different_one_does_not(
    client, messenger, ask
) -> None:
    client.post("/v1/asks", json=ask, headers=BELT)
    client.post("/v1/asks", json=ask, headers=BELT)  # a retry after a timeout
    first, retry = (post["nonce"] for post in messenger.posts)
    assert first == retry and len(first) == 25

    changed = [
        {**ask, "content_hash": "ffff" + "0" * 60},
        {**ask, "why": [{"provenance": "fresh", "text": "A different reason."}]},
        {**ask, "buttons": ask["buttons"][:1]},
    ]
    for body in changed:
        client.post("/v1/asks", json=body, headers=BELT)
    notice = {k: v for k, v in ask.items() if k not in ("why", "buttons")}
    client.post("/v1/notices", json=notice, headers=BELT)  # same request, another kind
    assert len({post["nonce"] for post in messenger.posts}) == 5


def test_a_card_can_reply_to_one_of_the_callers_own(client, messenger, ask) -> None:
    client.post("/v1/asks", json={**ask, "reply_to": "7001"}, headers=BELT)
    assert messenger.posts[-1]["reply_to"] == 7001

    messenger.missing = True  # the gateway says it is not this caller's card
    response = client.post("/v1/asks", json={**ask, "reply_to": "42"}, headers=BELT)
    assert response.status_code == 404


def test_preview_says_what_would_be_posted_and_posts_nothing(client, messenger, ask) -> None:
    response = client.post("/v1/asks/preview", json=ask, headers=BELT)
    preview = response.json()
    assert response.status_code == 200 and messenger.posts == []
    assert preview["body_chars"] == len(preview["content"]) and preview["body_limit"] == 2000
    assert f"<@{APPROVER}>" in preview["content"]  # counted as it would be sent

    client.post("/v1/asks", json=ask, headers=BELT)
    assert messenger.posts[0]["content"] == preview["content"]

    ask["sections"][1]["text"] = "y" * 5000
    assert client.post("/v1/asks/preview", json=ask, headers=BELT).status_code == 422
