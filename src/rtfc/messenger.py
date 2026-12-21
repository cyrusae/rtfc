"""The seam between the bot's logic and Discord.

The HTTP API talks to a Messenger; gateway.py implements it with discord.py and
the tests use a fake, so nothing but gateway.py needs a Discord connection.
"""

from dataclasses import dataclass
from typing import Protocol

from .contract import Button, Posted
from .custom_id import encode
from .render import Footer


@dataclass(frozen=True)
class ButtonSpec:
    custom_id: str
    label: str
    style: str


def button_specs(
    caller: str, request_id: str, content_hash: str, buttons: list[Button]
) -> list[ButtonSpec]:
    """Buttons in the order they are shown: green first, red second, the rest
    after, whatever order the caller sent. The approve and the refuse button are
    then in the same place on every card, which is what stops a habitual mis-tap."""
    return [
        ButtonSpec(encode(caller, request_id, content_hash, b.action), b.label, b.style)
        for b in sorted(buttons, key=lambda b: _POSITION.get(b.style, 2))
    ]


_POSITION = {"success": 0, "danger": 1}


class MessageNotFound(LookupError):
    """No such message, or it is not a card this caller posted."""


class Messenger(Protocol):
    def ready(self) -> bool: ...

    async def post(
        self,
        channel_id: int,
        *,
        caller: str,
        request_id: str,
        content: str,
        nonce: str,
        reply_to: int | None,
        mention: list[int],
        aside: str | None,
        footer: Footer,
        tone: str,
        buttons: list[ButtonSpec],
        overflow: list[str],
    ) -> Posted:
        """Post a card. Posting the same card again within a few minutes (same
        nonce) returns the first one and posts nothing, so a caller whose request
        timed out can retry. Raises MessageNotFound if reply_to is not one of
        this caller's cards in this channel."""
        ...

    async def edit(
        self,
        channel_id: int,
        message_id: int,
        *,
        caller: str,
        footer: Footer,
        tone: str,
        buttons: list[ButtonSpec] | None,
    ) -> None:
        """Replace the footer. buttons=None keeps them; an empty list removes them.
        Raises MessageNotFound unless the message is one of this caller's cards."""
        ...

    async def append_thread(
        self, channel_id: int, message_id: int, *, caller: str, messages: list[str]
    ) -> str:
        """Post messages in the card's thread, creating it if needed. Returns the
        thread ID. Raises MessageNotFound unless the message is this caller's card."""
        ...

    async def post_plain(self, channel_id: int, text: str) -> None: ...
