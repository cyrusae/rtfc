import pytest

from rtfc.config import Caller, Config
from rtfc.contract import Posted
from rtfc.messenger import MessageNotFound

BELT_CHANNEL, FALLBACK_CHANNEL, APPROVER, STRANGER = 111, 999, 42, 43


class FakeMessenger:
    """Records what the bot would have sent to Discord."""

    def __init__(self) -> None:
        self.posts: list[dict] = []
        self.edits: list[dict] = []
        self.threads: list[dict] = []
        self.plain: list[tuple[int, str]] = []
        self.is_ready = True

    def ready(self) -> bool:
        return self.is_ready

    async def post(self, channel_id, **kwargs) -> Posted:
        if kwargs.get("reply_to") and getattr(self, "missing", False):
            raise MessageNotFound(kwargs["reply_to"])
        self.posts.append({"channel_id": channel_id, **kwargs})
        return Posted(channel_id=str(channel_id), message_id=str(7000 + len(self.posts)))

    async def edit(self, channel_id, message_id, **kwargs) -> None:
        self.edits.append({"channel_id": channel_id, "message_id": message_id, **kwargs})

    async def append_thread(self, channel_id, message_id, **kwargs) -> str:
        self.threads.append({"channel_id": channel_id, "message_id": message_id, **kwargs})
        return str(message_id)

    async def post_plain(self, channel_id, text) -> None:
        self.plain.append((channel_id, text))


@pytest.fixture
def config() -> Config:
    return Config(
        fallback_channel=FALLBACK_CHANNEL,
        callers={
            "belt": Caller(
                "belt",
                token="belt-token",
                channel=BELT_CHANNEL,
                tap_url="http://belt.test/taps",
                tap_token="tap-token",
            ),
            "gate": Caller(
                "gate", token="gate-token", tap_url="http://gate.test/taps", tap_token="gate-tap"
            ),
            "quiet": Caller("quiet", token="quiet-token"),
        },
        approvers={BELT_CHANNEL: frozenset({APPROVER}), FALLBACK_CHANNEL: frozenset({APPROVER})},
    )


@pytest.fixture
def messenger() -> FakeMessenger:
    return FakeMessenger()


@pytest.fixture
def ask() -> dict:
    """The homelab gate's drain card from the design sketch, as a request body."""
    return {
        "request_id": "req-42",
        "content_hash": "9c1e" + "0" * 60,
        "title": "🔐 homelab",
        "requester": [
            {"label": "via", "value": "homelab-ops (Duet)", "trust": "client"},
            {"label": "says", "value": "re: your msg 15:40", "trust": "claimed"},
        ],
        "sections": [
            {"provenance": "fresh", "text": "Also I tidied up a bit."},
            {"provenance": "computed", "title": "drain_node", "text": "node: kabandha"},
            {"provenance": "ratified", "title": "gloss", "text": "drain_node: evict all pods"},
        ],
        "why": [{"provenance": "fresh", "text": "Moving Kabandha to wired ethernet."}],
        "buttons": [
            {"action": "approve_once", "label": "Approve once", "style": "success"},
            {"action": "deny", "label": "Deny", "style": "danger"},
        ],
    }
