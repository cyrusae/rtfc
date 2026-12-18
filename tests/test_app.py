import pytest
from fastapi.testclient import TestClient

from rtfc.app import create_app
from rtfc.custom_id import decode

from .conftest import BELT_CHANNEL, FALLBACK_CHANNEL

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
    assert post["footer"].startswith("**pending**")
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
    assert messenger.posts[0]["footer"].startswith("**cancelled**")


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
    assert edit["footer"].startswith("**superseded**")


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
    assert "Lot 7" in first and "[agent-written]" not in first
    assert "[agent-written]\nI think" in second


def test_thread_post_needs_at_least_one_section(client) -> None:
    post = {"channel_id": str(BELT_CHANNEL), "sections": []}
    assert client.post("/v1/messages/7001/thread", json=post, headers=BELT).status_code == 422
