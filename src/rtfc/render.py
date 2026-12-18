"""Card layout: the part the bot enforces so each caller does not have to.

Computed and ratified content leads; agent-written text goes last and is
labelled. The bot renders the requester line and the footer itself, and owns
length. This enforces layout, not truth: a caller can mislabel agent text as
computed and the bot cannot tell.

How each kind of text is shown:

- Computed text is verbatim, in a code block.
- Ratified and agent-written text is prose behind a quote bar, under a label
  the bot writes. It may use Discord markdown (bold, italics, lists, code
  spans). It cannot leave the quote: every line gets the bar, and code fences,
  headings and masked links are neutralised. So anything not behind a bar or in
  a code block was written by the bot.

A card is two parts. The body (message content) is written once and never
edited. The footer (an embed) is the only part status changes touch, so the bot
can update a card without remembering what was on it.
"""

import re
from dataclasses import dataclass
from datetime import datetime

from .contract import Card, Provenance, Section, Trust

MESSAGE_LIMIT = 2000  # Discord's cap on message content
SHOWN_HASH_CHARS = 8
_CHUNK = MESSAGE_LIMIT - 200  # room for a label and code fences around a thread message

_TRUST_MARK = {
    Trust.verified: "✓ verified",
    Trust.client: "client says",
    Trust.claimed: "unverified",
}
_LABEL = {
    Provenance.computed: None,
    Provenance.ratified: "approved earlier",
    Provenance.fresh: "agent-written",
}


class CardTooLong(ValueError):
    """The computed content alone does not fit. It is never the part that gets cut."""


@dataclass(frozen=True)
class Rendered:
    content: str
    overflow: list[str]  # posted in a thread under the card, in order


def _plain(text: str) -> str:
    """One line of text shown as-is: no markdown of its own, no line breaks."""
    return re.sub(r"([\\*_~`|\[\]<>#])", r"\\\1", " ".join(text.split()))


def _heading(provenance: Provenance, title: str | None) -> str | None:
    """The line above a block. The bot writes it; the title is the caller's."""
    parts = [f"**{_plain(title)}**"] if title else []
    if label := _LABEL[provenance]:
        parts.append(f"*{label}*")
    return " · ".join(parts) or None


def _body_lines(provenance: Provenance, text: str) -> list[str]:
    """The text as lines, none longer than a thread message can hold."""
    lines = [
        line[i : i + _CHUNK] for line in text.split("\n") for i in range(0, len(line) or 1, _CHUNK)
    ]
    if provenance is Provenance.computed:
        return [line.replace("```", "'''") for line in lines]
    return ["> " + _contained(line) for line in lines]


def _contained(line: str) -> str:
    """Markdown stays, but nothing that could end the quote, shout over the
    card or disguise a link."""
    line = line.replace("```", "'''").replace("](", "]\\(")
    return re.sub(r"^(\s*)(-?#|>)", r"\1\\\2", line)


def _wrap(provenance: Provenance, heading: str | None, lines: list[str]) -> str:
    body = "\n".join(lines)
    if provenance is Provenance.computed:
        body = f"```\n{body}\n```"
    return f"{heading}\n{body}" if heading else body


@dataclass(frozen=True)
class _Block:
    provenance: Provenance
    title: str | None
    text: str

    def whole(self) -> str:
        return _wrap(
            self.provenance,
            _heading(self.provenance, self.title),
            _body_lines(self.provenance, self.text),
        )

    def messages(self) -> list[str]:
        """The same block as thread messages, split between lines, nothing cut."""
        heading = _heading(self.provenance, self.title)
        groups: list[list[str]] = [[]]
        for line in _body_lines(self.provenance, self.text):
            if groups[-1] and sum(len(x) + 1 for x in groups[-1]) + len(line) > _CHUNK:
                groups.append([])
            groups[-1].append(line)
        return [
            _wrap(self.provenance, heading if i == 0 else f"{heading or '…'} *(continued)*", g)
            for i, g in enumerate(groups)
        ]


def _blocks(sections: list[Section], why: list = ()) -> list[_Block]:
    """Computed first, then ratified, then agent-written; a why follows the
    sections of its own kind."""
    return [
        block
        for provenance in Provenance
        for block in [
            *(_Block(provenance, s.title, s.text) for s in sections if s.provenance is provenance),
            *(_Block(provenance, "Why", w.text) for w in why if w.provenance is provenance),
        ]
    ]


def render_card(card: Card, caller: str) -> Rendered:
    head = [f"**{_plain(card.title)}** · via `{caller}`"]
    if card.requester:
        # Small print, one line: who is asking, and how far each part is vouched for.
        head.append(
            "-# "
            + " · ".join(
                f"**{_plain(line.label)}** {_plain(line.value)} *({_TRUST_MARK[line.trust]})*"
                for line in card.requester
            )
        )
    blocks = _blocks(card.sections, getattr(card, "why", []))
    in_thread: set[Provenance] = set()

    def assemble() -> str:
        parts = head + [b.whole() for b in blocks if b.provenance not in in_thread]
        parts += [f"-# 🧵 *{_LABEL[p]}* text is in the thread below" for p in in_thread]
        return "\n".join(parts)

    # Agent-written text is the first to move to the thread, then ratified text.
    for provenance in (Provenance.fresh, Provenance.ratified):
        if len(assemble()) <= MESSAGE_LIMIT:
            break
        if any(b.provenance is provenance for b in blocks):
            in_thread.add(provenance)
    content = assemble()
    if len(content) > MESSAGE_LIMIT:
        raise CardTooLong(
            f"computed content needs {len(content)} characters; a card holds {MESSAGE_LIMIT}"
        )
    overflow = [m for b in blocks if b.provenance in in_thread for m in b.messages()]
    return Rendered(content=content, overflow=overflow)


def render_thread(sections: list[Section]) -> list[str]:
    """Messages for a card's thread: computed first, agent-written last, each
    labelled as on the card. Nothing is cut; long text continues in the next message."""
    return [message for block in _blocks(sections) for message in block.messages()]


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
