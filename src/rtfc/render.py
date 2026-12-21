"""Card layout: the part the bot enforces so each caller does not have to.

Computed and ratified content leads; agent-written text goes last and is
labelled. The bot renders the requester line and the footer itself, and owns
length. This enforces layout, not truth: a caller can mislabel agent text as
computed and the bot cannot tell.

How each kind of text is shown:

- Computed text is verbatim, in a code block.
- Computed facts and rows are formatted by the bot from escaped parts: a label
  in italics, money in bold, an identifier as a code span, a row as a bullet.
  The caller sends no markup, so these too show only what the caller's code put
  there. They have no quote bar: a bar means a person or an agent wrote it.
- Ratified and agent-written text is prose behind a quote bar, under a label
  the bot writes. It may use Discord markdown (bold, italics, lists, code
  spans). It cannot leave the quote: every line gets the bar, and code fences,
  headings and masked links are neutralised. So anything not behind a bar or in
  a code block was written by the bot.

A card is two parts. The body (message content) holds the title, requester,
computed and ratified text, in the larger type; it is written once and never
edited. The embed under it holds agent-written text in smaller type and, below
that, the status. A status change rewrites the embed, copying the agent-written
text back from the message itself, so the bot still remembers nothing.
"""

import re
from dataclasses import dataclass
from datetime import datetime

from .contract import Card, Fact, Provenance, Section, Trust

MESSAGE_LIMIT = 2000  # Discord's cap on message content
SHOWN_HASH_CHARS = 8
ASIDE_LIMIT = 3500  # the embed's description holds 4,096; an embed 6,000 in all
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
    content: str  # the message body: title, requester, computed and ratified text
    aside: str | None  # agent-written text, shown in the embed above the status
    overflow: list[str]  # posted in a thread under the card, in order


_ESCAPE = re.compile(r"([\\*_~`|\[\]<>#])")
# A line that would become a list item (and, if numbered, be renumbered).
_LIST_START = re.compile(r"^(\s*)(?:([-+])|(\d+)(?=[.)]))")


def _unlist(match: re.Match) -> str:
    indent, bullet, number = match.groups()
    return f"{indent}\\{bullet}" if bullet else f"{indent}{number}\\"


def _plain(text: str) -> str:
    """One line of text shown as-is: no markdown of its own, no line breaks."""
    return _ESCAPE.sub(r"\\\1", " ".join(text.split()))


def _heading(provenance: Provenance, title: str | None) -> str | None:
    """The line above a block. The bot writes it; the title is the caller's."""
    parts = [f"**{_plain(title)}**"] if title else []
    if label := _LABEL[provenance]:
        parts.append(f"*{label}*")
    return " · ".join(parts) or None


def _body_lines(provenance: Provenance, text: str, thread: bool = False) -> list[str]:
    """The text as lines, none longer than a thread message can hold.

    On a card, computed text is verbatim in a code block. In a thread it is
    reference reading, so it is quoted like everything else there, with its
    markdown characters escaped so that it still shows exactly as written."""
    literal = provenance is Provenance.computed
    size = _CHUNK // 2 if literal and thread else _CHUNK  # escaping can double a line
    lines = [
        line[i : i + size] for line in text.split("\n") for i in range(0, len(line) or 1, size)
    ]
    if literal and not thread:
        return [line.replace("```", "'''") for line in lines]
    if literal:
        return ["> " + _LIST_START.sub(_unlist, _ESCAPE.sub(r"\\\1", line)) for line in lines]
    return ["> " + _contained(line) for line in lines]


def _contained(line: str) -> str:
    """Markdown stays, but nothing that could end the quote, shout over the
    card or disguise a link."""
    line = line.replace("```", "'''").replace("](", "]\\(")
    # A bare link would make Discord add a preview embed next to the bot's own.
    line = re.sub(r"(?<!<)(https?://[^\s<>)]+)", r"<\1>", line)
    return re.sub(r"^(\s*)(-?#|>)", r"\1\\\2", line)


def _fact(fact: Fact) -> str:
    """`*label* value note`, with the value shown according to its role."""
    if fact.role == "id":
        value = "`" + " ".join(fact.value.replace("`", "'").split()) + "`"
    elif fact.role == "money":
        value = f"**{_plain(fact.value)}**"
    else:
        value = _plain(fact.value)
    parts = [f"*{_plain(fact.label)}*" if fact.label else None, value]
    parts.append(_plain(fact.note) if fact.note else None)
    return " ".join(part for part in parts if part)


def _formatted(section: Section) -> tuple[str, ...] | None:
    """Facts as one line each; rows as one bullet each. None for a text section."""
    if section.facts is not None:
        return tuple(_fact(fact) for fact in section.facts)
    if section.rows is not None:
        return tuple(
            "- " + " · ".join([f"**{_plain(row.title)}**", *(_fact(f) for f in row.facts)])
            for row in section.rows
        )
    return None


@dataclass(frozen=True)
class _Block:
    provenance: Provenance
    title: str | None
    text: str | None
    in_thread: bool = False  # the caller asked for it to go in the thread
    formatted: tuple[str, ...] | None = None  # facts or rows, already rendered

    def _lines(self, thread: bool) -> list[str]:
        if self.formatted is None:
            return _body_lines(self.provenance, self.text, thread)
        # Formatted lines look the same on a card and in a thread.
        return [
            line[i : i + _CHUNK] for line in self.formatted for i in range(0, len(line), _CHUNK)
        ]

    def _wrap(self, heading: str | None, lines: list[str], thread: bool) -> str:
        body = "\n".join(lines)
        if self.formatted is None and self.provenance is Provenance.computed and not thread:
            body = f"```\n{body}\n```"
        return f"{heading}\n{body}" if heading else body

    def whole(self) -> str:
        return self._wrap(_heading(self.provenance, self.title), self._lines(False), False)

    def messages(self) -> list[str]:
        """The same block as thread messages, split between lines, nothing cut."""
        heading = _heading(self.provenance, self.title)
        groups: list[list[str]] = [[]]
        for line in self._lines(True):
            if groups[-1] and sum(len(x) + 1 for x in groups[-1]) + len(line) > _CHUNK:
                groups.append([])
            groups[-1].append(line)
        return [
            self._wrap(heading if i == 0 else f"{heading or '…'} *(continued)*", g, True)
            for i, g in enumerate(groups)
        ]


def _blocks(sections: list[Section], why: list = ()) -> list[_Block]:
    """Computed first, then ratified, then agent-written; a why follows the
    sections of its own kind."""
    return [
        block
        for provenance in Provenance
        for block in [
            *(
                _Block(
                    provenance,
                    s.title,
                    s.text,
                    s.place == "thread",
                    _formatted(s),
                )
                for s in sections
                if s.provenance is provenance
            ),
            *(_Block(provenance, "Why", w.text) for w in why if w.provenance is provenance),
        ]
    ]


def render_card(card: Card, caller: str, mention: list[int] = ()) -> Rendered:
    """`mention` is the user IDs to ping, for a card that needs a tap. They go on
    the first line: only a mention in the message body sends a notification."""
    first = f"**{_plain(card.title)}** · via `{caller}`"
    head = [" · ".join([first, *(f"<@{user_id}>" for user_id in mention)])]
    if card.requester:
        # Small print, one line: who is asking, and how far each part is vouched for.
        head.append(
            "-# "
            + " · ".join(
                f"**{_plain(line.label)}** {_plain(line.value)} *({_TRUST_MARK[line.trust]})*"
                for line in card.requester
            )
        )
    every = _blocks(card.sections, getattr(card, "why", []))
    # Sections the caller placed in the thread (a protocol's full text, say).
    placed = [b for b in every if b.in_thread]
    blocks = [b for b in every if not b.in_thread]
    in_thread: set[Provenance] = set()

    def pointer(provenance: Provenance) -> str:
        return f"🧵 *{_LABEL[provenance]}* text is in the thread below"

    def body() -> str:
        parts = head + [
            b.whole()
            for b in blocks
            if b.provenance is not Provenance.fresh and b.provenance not in in_thread
        ]
        if Provenance.ratified in in_thread:
            parts.append("-# " + pointer(Provenance.ratified))
        if placed:
            titles = ", ".join(f"**{_plain(b.title)}**" if b.title else "more" for b in placed)
            parts.append(f"-# 🧵 In the thread below: {titles}")
        return "\n".join(parts)

    def aside() -> str:
        if Provenance.fresh in in_thread:
            return pointer(Provenance.fresh)
        return "\n".join(b.whole() for b in blocks if b.provenance is Provenance.fresh)

    # Each part overflows on its own: agent-written text out of the embed,
    # ratified text out of the body. Computed text is never moved.
    if len(aside()) > ASIDE_LIMIT:
        in_thread.add(Provenance.fresh)
    if len(body()) > MESSAGE_LIMIT and any(b.provenance is Provenance.ratified for b in blocks):
        in_thread.add(Provenance.ratified)
    content = body()
    if len(content) > MESSAGE_LIMIT:
        raise CardTooLong(
            f"computed content needs {len(content)} characters; a card holds {MESSAGE_LIMIT}"
        )
    # In the thread, ratified text still comes before agent-written text.
    overflow = [m for b in every if b.in_thread or b.provenance in in_thread for m in b.messages()]
    return Rendered(content=content, aside=aside() or None, overflow=overflow)


def render_thread(sections: list[Section]) -> list[str]:
    """Messages for a card's thread: computed first, agent-written last, each
    labelled as on the card. Nothing is cut; long text continues in the next message."""
    return [message for block in _blocks(sections) for message in block.messages()]


def _stamp(when: datetime) -> str:
    """Discord shows this in the reader's own time zone."""
    return f"<t:{int(when.timestamp())}:t>"


@dataclass(frozen=True)
class Footer:
    """The mechanical footer: the status, and under it expiry, hash prefix, who
    tapped and when, and the caller's detail."""

    status: str
    text: str


def render_footer(
    status: str,
    hash_prefix: str,
    *,
    detail: str | None = None,
    expires_at: datetime | None = None,
    tapped_by: str | None = None,
    tapped_at: datetime | None = None,
) -> Footer:
    first = [f"expires {_stamp(expires_at)}"] if expires_at else []
    first.append(f"`#{hash_prefix[:SHOWN_HASH_CHARS]}`")
    if tapped_by:
        first.insert(
            0, f"tapped by {_plain(tapped_by)}" + (f" at {_stamp(tapped_at)}" if tapped_at else "")
        )
    lines = [" · ".join(first)]
    if detail:
        lines.append(detail)
    return Footer(status, "\n".join(lines))
