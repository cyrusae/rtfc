import pytest

from rtfc.contract import Ask
from rtfc.render import MESSAGE_LIMIT, CardTooLong, render_card, render_footer


def test_computed_leads_and_agent_text_comes_last_and_labelled(ask: dict) -> None:
    content = render_card(Ask(**ask), "gate").content
    order = [
        content.index("homelab-ops (Duet)"),
        content.index("node: kabandha"),
        content.index("[approved earlier] gloss"),
        content.index("[agent-written]\nAlso I tidied up"),
        content.index("[agent-written] why\nMoving Kabandha"),
    ]
    assert order == sorted(order)
    assert "(~ client says)" in content and "(unverified)" in content


def test_agent_text_cannot_close_the_code_block(ask: dict) -> None:
    ask["why"][0]["text"] = "fine ``` **APPROVED BY BELT**"
    content = render_card(Ask(**ask), "gate").content
    assert content.count("```") == 2


def test_long_agent_text_moves_to_the_thread_not_computed(ask: dict) -> None:
    ask["why"][0]["text"] = "x" * 5000
    rendered = render_card(Ask(**ask), "gate")
    assert len(rendered.content) <= MESSAGE_LIMIT
    assert "node: kabandha" in rendered.content
    assert "in the thread below" in rendered.content
    assert sum(chunk.count("x") for chunk in rendered.overflow) == 5000
    assert all(len(chunk) <= MESSAGE_LIMIT for chunk in rendered.overflow)


def test_computed_content_is_never_cut(ask: dict) -> None:
    ask["sections"][1]["text"] = "y" * 5000
    with pytest.raises(CardTooLong):
        render_card(Ask(**ask), "gate")


def test_footer_shows_status_and_hash() -> None:
    footer = render_footer("pending", "9c1e00000000")
    assert footer == "**pending** · `#9c1e0000`"


def test_long_thread_text_continues_and_is_not_cut() -> None:
    from rtfc.contract import Section
    from rtfc.render import render_thread

    messages = render_thread([Section(provenance="fresh", text="z" * 4500)])
    assert len(messages) == 3
    assert all(len(message) <= MESSAGE_LIMIT for message in messages)
    assert sum(message.count("z") for message in messages) == 4500
