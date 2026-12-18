"""Card layout: the part the bot enforces so each caller does not have to.

Computed and ratified content leads; agent-written text goes last and is
labelled. The bot renders the requester block and the footer itself, and owns
length. This enforces layout, not truth: a caller can mislabel agent text as
computed and the bot cannot tell.

A card is two parts. The body (message content, one code block) is written once
and never edited. The footer (an embed) is the only part status changes touch,
so the bot can update a card without remembering what was on it.
"""

from dataclasses import dataclass
from datetime import datetime

from .contract import Card, Provenance, Section, Trust

MESSAGE_LIMIT = 2000  # Discord's cap on message content
SHOWN_HASH_CHARS = 8
RULE = "─" * 34

_TRUST_MARK = {
    Trust.verified: "✓ verified",
    Trust.client: "~ client says",
    Trust.claimed: "unverified",
}
_LABEL = {
    Provenance.computed: None,
    Provenance.ratified: "[approved earlier]",
    Provenance.fresh: "[agent-written]",
}
_SPILLED = {
    Provenance.fresh: "[agent-written] in the thread below",
    Provenance.ratified: "[approved earlier] in the thread below",
}


class CardTooLong(ValueError):
    """The computed content alone does not fit. It is never the part that gets cut."""


@dataclass(frozen=True)
class Rendered:
    content: str
    overflow: list[str]  # posted in a thread under the card, in order


def _safe(text: str) -> str:
    """Card text sits in a code block; keep any of it from closing the block."""
    return text.replace("```", "'''")


def _block(label: str | None, title: str | None, text: str) -> str:
    heading = " ".join(part for part in (label, title) if part)
    return _safe(f"{heading}\n{text}" if heading else text)


def _fence(blocks: list[str]) -> str:
    return "```\n" + f"\n{RULE}\n".join(blocks) + "\n```"


def render_card(card: Card, caller: str) -> Rendered:
    head = f"**{_safe(card.title).replace('*', '')}** · via `{caller}`\n"

    requester = [
        f"{line.label}: {line.value}  ({_TRUST_MARK[line.trust]})" for line in card.requester
    ]
    why = getattr(card, "why", [])
    groups: dict[Provenance, list[str]] = {
        Provenance.computed: [
            _block(None, s.title, s.text)
            for s in card.sections
            if s.provenance is Provenance.computed
        ],
        Provenance.ratified: [
            _block("[approved earlier]", s.title, s.text)
            for s in card.sections
            if s.provenance is Provenance.ratified
        ]
        + [
            _block("[approved earlier] why", None, w.text)
            for w in why
            if w.provenance is Provenance.ratified
        ],
        Provenance.fresh: [
            _block("[agent-written]", s.title, s.text)
            for s in card.sections
            if s.provenance is Provenance.fresh
        ]
        + [
            _block("[agent-written] why", None, w.text)
            for w in why
            if w.provenance is Provenance.fresh
        ],
    }
    lead = [_safe("\n".join(requester))] if requester else []

    def assemble() -> str:
        blocks = lead + [block for group in groups.values() for block in group]
        return head + _fence(blocks or ["(no details)"])

    overflow: list[str] = []
    # Agent-written text is the first to move to the thread, then ratified text.
    for provenance in (Provenance.fresh, Provenance.ratified):
        if len(assemble()) <= MESSAGE_LIMIT:
            break
        if groups[provenance]:
            overflow = [c for block in groups[provenance] for c in _chunks(block)] + overflow
            groups[provenance] = [_SPILLED[provenance]]
    content = assemble()
    if len(content) > MESSAGE_LIMIT:
        raise CardTooLong(
            f"computed content needs {len(content)} characters; a card holds {MESSAGE_LIMIT}"
        )
    return Rendered(content=content, overflow=overflow)


def _chunks(block: str, size: int = MESSAGE_LIMIT - 20) -> list[str]:
    return [_fence([block[i : i + size]]) for i in range(0, len(block), size)]


def render_thread(sections: list[Section]) -> list[str]:
    """Messages for a card's thread: computed first, agent-written last, each
    labelled as on the card. Nothing is cut; long text continues in the next message."""
    return [
        chunk
        for provenance in Provenance
        for section in sections
        if section.provenance is provenance
        for chunk in _chunks(_block(_LABEL[provenance], section.title, section.text))
    ]


def _stamp(when: datetime) -> str:
    """Discord shows this in the reader's own time zone."""
    return f"<t:{int(when.timestamp())}:t>"


def render_footer(
    status: str,
    hash_prefix: str,
    *,
    detail: str | None = None,
    expires_at: datetime | None = None,
    tapped_by: str | None = None,
    tapped_at: datetime | None = None,
) -> str:
    """The mechanical footer: status, expiry, hash prefix, who tapped and when."""
    first = [f"**{status}**"]
    if expires_at:
        first.append(f"expires {_stamp(expires_at)}")
    first.append(f"`#{hash_prefix[:SHOWN_HASH_CHARS]}`")
    lines = [" · ".join(first)]
    if tapped_by:
        lines.append(f"tapped by {tapped_by}" + (f" at {_stamp(tapped_at)}" if tapped_at else ""))
    if detail:
        lines.append(detail)
    return "\n".join(lines)
