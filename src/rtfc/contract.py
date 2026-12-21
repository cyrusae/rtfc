"""The HTTP contract between a caller (belt, a homelab gate) and the bot.

The caller computes the card; the bot delivers it. Nothing here knows about
budgets, grants, plans or Kubernetes. Design: Notion, "Approval bot (the asker)".
"""

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

# These bounds exist so a button's custom_id always fits Discord's 100 characters
# (see custom_id.py). A UUID fits in a request ID.
RequestId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.-]{1,40}$")]
ContentHash = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{12,128}$")]
# A Discord ID, as a string: they are too big for JSON numbers in some clients.
Snowflake = Annotated[str, Field(pattern=r"^[0-9]{1,20}$")]
ActionKey = Annotated[str, StringConstraints(pattern=r"^[a-z0-9_]{1,24}$")]


class Provenance(StrEnum):
    """Where a piece of card text came from. The bot orders and labels by this."""

    computed = "computed"  # the caller calculated it: numbers, the verbatim call, a dry run
    ratified = "ratified"  # rendered from something the human approved earlier
    fresh = "fresh"  # an agent wrote it for this request


class Trust(StrEnum):
    """How much a line about the requester can be believed."""

    verified = "verified"  # a per-consumer credential the caller checked
    client = "client"  # asserted by client software (handshake name, headers)
    claimed = "claimed"  # asserted by the model itself


class Section(BaseModel):
    provenance: Provenance
    text: str = Field(min_length=1)
    title: str | None = None
    # "thread" posts the section under the card, not on it, and the card says so
    # by title. For long reference text such as a protocol being registered. The
    # caller's hash should still cover it: a tap approves the thread's text too.
    place: Literal["card", "thread"] = "card"


class WhyPart(BaseModel):
    """One part of the why. Ratified covers what was fixed in advance; wherever an
    agent exercised discretion, it says why, fresh."""

    provenance: Literal[Provenance.ratified, Provenance.fresh]
    text: str = Field(min_length=1)


class RequesterLine(BaseModel):
    """The requester is the agent that asked. The caller passes it along; the bot
    shows it and never interprets it."""

    label: str = Field(min_length=1, max_length=20)
    value: str = Field(min_length=1, max_length=120)
    trust: Trust


class Button(BaseModel):
    """Defined by the caller. The bot passes back whichever action was tapped."""

    action: ActionKey
    label: str = Field(min_length=1, max_length=80)
    style: Literal["primary", "secondary", "success", "danger"] = "secondary"


class Card(BaseModel):
    request_id: RequestId
    content_hash: ContentHash
    title: str = Field(min_length=1, max_length=100)
    requester: list[RequesterLine] = []
    sections: list[Section] = []
    expires_at: datetime | None = None
    # Post as a reply to one of the caller's own cards in the same channel: a
    # cancel under the plan it cancels, a new version under the one it replaces.
    reply_to: Snowflake | None = None


class Ask(Card):
    """A card with buttons. Every ask carries a why."""

    why: list[WhyPart] = Field(min_length=1)
    buttons: list[Button] = Field(min_length=1, max_length=5)


# The colour of the footer's edge. The caller chooses, because a status is free
# text and only the caller knows whether "resumed" is good news.
Tone = Literal["pending", "good", "bad", "warn", "neutral"]


class Notice(Card):
    """A card with no buttons (belt's cancels are these)."""

    why: list[WhyPart] = []
    status: str = Field(default="notice", max_length=60)
    tone: Tone = "neutral"


class Posted(BaseModel):
    """Returned when the bot posts. The caller stores it: status changes that do
    not come from a tap (superseded, cancelled, expired) need it."""

    channel_id: Snowflake
    message_id: str
    thread_id: str | None = None


class Outcome(BaseModel):
    """What the card's footer should now say. The caller is the only source of
    this: a card never shows "approved" until the caller says so."""

    status: str = Field(min_length=1, max_length=60)
    detail: str | None = Field(default=None, max_length=300)
    tone: Tone = "neutral"
    expires_at: datetime | None = None
    # None keeps the buttons as they are; an empty list removes them. A plan's
    # message can keep a standing "Pause all" by returning just that button.
    buttons: list[Button] | None = None


class StatusUpdate(Outcome):
    """Body of PUT /v1/messages/{message_id}/status."""

    channel_id: Snowflake
    request_id: RequestId
    content_hash: ContentHash


class ThreadPost(BaseModel):
    """Body of POST /v1/messages/{message_id}/thread: more text under a card.
    Agent commentary, the lots drawn on a grant, the full text of a protocol.
    Sections are ordered and labelled by provenance, as on a card."""

    channel_id: Snowflake
    sections: list[Section] = Field(min_length=1, max_length=20)


class ThreadPosted(BaseModel):
    thread_id: str


class Tap(BaseModel):
    """What the bot POSTs to the caller's tap_url. The caller answers with an
    Outcome. It must compare hash_prefix to the request's current hash, so a tap
    on a stale card does nothing, and treat repeat taps as harmless."""

    caller: str
    request_id: str
    hash_prefix: str
    action: str
    user_id: str
    user_name: str
    tapped_at: datetime
    channel_id: Snowflake
    message_id: str
