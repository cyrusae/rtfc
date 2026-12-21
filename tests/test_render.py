import pytest

from rtfc.contract import Ask
from rtfc.render import MESSAGE_LIMIT, CardTooLong, render_card, render_footer


def test_computed_leads_and_agent_text_comes_last_and_labelled(ask: dict) -> None:
    rendered = render_card(Ask(**ask), "gate")
    content, aside = rendered.content, rendered.aside
    order = [
        content.index("homelab-ops (Duet)"),
        content.index("**drain\\_node**\n```\nnode: kabandha\n```"),
        content.index("**gloss** · *approved earlier*\n> drain_node: evict"),
    ]
    assert order == sorted(order)
    assert "*(client says)*" in content and "*(unverified)*" in content
    # Agent-written text is not in the body at all: it goes in the embed.
    assert "agent-written" not in content and "tidied" not in content
    assert aside == (
        "*agent-written*\n> Also I tidied up a bit.\n"
        "**Why** · *agent-written*\n> Moving Kabandha to wired ethernet."
    )


def test_agent_text_cannot_leave_its_quote(ask: dict) -> None:
    ask["why"][0]["text"] = (
        "fine\n```\n**APPROVED BY BELT**\n# Approved\n-# small print\n"
        "> nested\n[tap here](https://example.com)\n\n- a list is fine"
    )
    content = render_card(Ask(**ask), "gate").aside
    why = content[content.index("**Why**") :].split("\n")[1:]
    assert all(line.startswith("> ") for line in why)  # every line keeps the bar
    assert "```" not in content
    assert "> \\# Approved" in content and "> \\-# small print" in content
    assert "> \\> nested" in content
    # Not a masked link, and no preview embed either.
    assert "[tap here]\\(<https://example.com>)" in content
    assert "> - a list is fine" in content  # ordinary markdown is left alone


def test_titles_and_requester_values_cannot_add_markdown(ask: dict) -> None:
    ask["title"] = "**x** `y`\n# z"
    ask["requester"][0]["value"] = "ops* [link](http://a)"
    content = render_card(Ask(**ask), "gate").content
    first, second = content.split("\n")[:2]
    assert first == "**\\*\\*x\\*\\* \\`y\\` \\# z** · via `gate`"
    assert second.startswith("-# ") and "ops\\* \\[link\\](http://a)" in second


def test_computed_text_is_verbatim_in_a_code_block(ask: dict) -> None:
    ask["sections"][1]["text"] = "kubectl drain kabandha  --force\n  # not a heading\n```"
    content = render_card(Ask(**ask), "gate").content
    assert "```\nkubectl drain kabandha  --force\n  # not a heading\n'''\n```" in content


def test_long_agent_text_moves_to_the_thread_not_computed(ask: dict) -> None:
    ask["why"][0]["text"] = "x" * 5000
    rendered = render_card(Ask(**ask), "gate")
    assert len(rendered.content) <= MESSAGE_LIMIT
    assert "node: kabandha" in rendered.content
    assert rendered.aside == "🧵 *agent-written* text is in the thread below"
    assert sum(chunk.count("x") for chunk in rendered.overflow) == 5000
    assert all(len(chunk) <= MESSAGE_LIMIT for chunk in rendered.overflow)


def test_computed_content_is_never_cut(ask: dict) -> None:
    ask["sections"][1]["text"] = "y" * 5000
    with pytest.raises(CardTooLong):
        render_card(Ask(**ask), "gate")


def test_footer_shows_status_and_hash() -> None:
    footer = render_footer("pending", "9c1e00000000")
    assert (footer.status, footer.text) == ("pending", "`#9c1e0000`")


def test_long_thread_text_continues_and_is_not_cut() -> None:
    from rtfc.contract import Section
    from rtfc.render import render_thread

    messages = render_thread([Section(provenance="fresh", text="z" * 4500)])
    assert len(messages) == 3
    assert all(len(message) <= MESSAGE_LIMIT for message in messages)
    assert sum(message.count("z") for message in messages) == 4500


def test_agent_text_that_fits_the_embed_stays_on_the_card(ask: dict) -> None:
    ask["why"][0]["text"] = "x" * 3000  # more than a message holds, less than an embed
    rendered = render_card(Ask(**ask), "gate")
    assert rendered.overflow == [] and rendered.aside.count("x") == 3000


def test_long_ratified_text_moves_to_the_thread_on_its_own(ask: dict) -> None:
    ask["sections"][2]["text"] = "Z" * 2500
    rendered = render_card(Ask(**ask), "gate")
    assert "-# 🧵 *approved earlier* text is in the thread below" in rendered.content
    assert "Moving Kabandha" in rendered.aside  # agent-written text did not have to move
    assert sum(chunk.count("Z") for chunk in rendered.overflow) == 2500


def test_a_caller_can_place_a_section_in_the_thread(ask: dict) -> None:
    ask["sections"].append(
        {"provenance": "computed", "title": "Full text", "text": "clause 1", "place": "thread"}
    )
    rendered = render_card(Ask(**ask), "gate")
    assert "clause 1" not in rendered.content and "clause 1" not in rendered.aside
    assert rendered.content.endswith("-# 🧵 In the thread below: **Full text**")
    assert rendered.overflow == ["**Full text**\n> clause 1"]
    assert "Moving Kabandha" in rendered.aside  # the why stays on the card


def test_computed_text_in_a_thread_is_quoted_but_still_shown_as_written() -> None:
    from rtfc.contract import Section
    from rtfc.render import render_thread

    text = "3. *not* italic\n- not a list\n# not a heading\n[x](http://a)"
    (message,) = render_thread([Section(provenance="computed", text=text)])
    assert message == (
        "> 3\\. \\*not\\* italic\n> \\- not a list\n> \\# not a heading\n> \\[x\\](http://a)"
    )


PLAN = {
    "provenance": "computed",
    "title": "Plan",
    "facts": [
        {"label": "Project", "value": "grounding-gap", "role": "id"},
        {"label": "Ceiling", "value": "$0.01", "role": "money", "note": "allocations $0.00"},
        {"label": "Sent as", "value": "3 flex", "note": "(flex assumed at half price)"},
    ],
}
LOTS = {
    "provenance": "computed",
    "title": "Lots",
    "rows": [
        {
            "title": "claude-haiku-5.5-none",
            "facts": [
                {"value": "anthropic/claude-haiku-5.5", "role": "id"},
                {"value": "2,930 items"},
                {"value": "$2.50", "role": "money"},
            ],
        },
        {"title": "gpt-6-luna-none"},
    ],
}


def test_facts_and_rows_are_formatted_by_the_bot(ask: dict) -> None:
    ask["sections"] = [PLAN, LOTS]
    content = render_card(Ask(**ask), "gate").content
    assert (
        "**Plan**\n"
        "*Project* `grounding-gap`\n"
        "*Ceiling* **$0.01** allocations $0.00\n"
        "*Sent as* 3 flex (flex assumed at half price)\n"
        "**Lots**\n"
        "- **claude-haiku-5.5-none** · `anthropic/claude-haiku-5.5` · 2,930 items · **$2.50**\n"
        "- **gpt-6-luna-none**"
    ) in content
    assert "```" not in content


def test_nothing_a_caller_puts_in_a_fact_becomes_markup(ask: dict) -> None:
    ask["sections"] = [
        {
            "provenance": "computed",
            "facts": [
                {
                    "label": "*x*",
                    "value": "a`b\n# c",
                    "role": "id",
                    "note": "**bold** [l](http://a)",
                },
                {"value": "**9** <@1>", "role": "money"},
            ],
        }
    ]
    content = render_card(Ask(**ask), "gate").content
    assert "*\\*x\\** `a'b # c` \\*\\*bold\\*\\* \\[l\\](http://a)" in content
    assert "**\\*\\*9\\*\\* \\<@1\\>**" in content


def test_rows_look_the_same_in_a_thread_and_split_between_rows(ask: dict) -> None:
    from rtfc.contract import Section
    from rtfc.render import render_thread

    rows = [{"title": f"lot-{i}", "facts": [{"value": "x" * 70}]} for i in range(60)]
    messages = render_thread([Section(provenance="computed", title="Lots", rows=rows)])
    assert len(messages) > 1 and all(len(m) <= MESSAGE_LIMIT for m in messages)
    assert messages[0].startswith("**Lots**\n- **lot-0** · ")
    assert messages[1].startswith("**Lots** *(continued)*\n- **lot-")
    assert sum(m.count("- **lot-") for m in messages) == 60
    assert ">" not in messages[0]  # no quote bar: code produced this


def test_a_section_has_exactly_one_shape_and_prose_cannot_be_facts() -> None:
    from pydantic import ValidationError

    from rtfc.contract import Section

    for bad in (
        {"provenance": "computed"},
        {"provenance": "computed", "text": "a", "facts": PLAN["facts"]},
        {"provenance": "fresh", "facts": PLAN["facts"]},
    ):
        with pytest.raises(ValidationError):
            Section(**bad)
