from pathlib import Path

import pytest

from rtfc.config import ConfigError, load

EXAMPLE = Path(__file__).parent.parent / "config.example.toml"
ENV = {
    "RTFC_TOKEN_BELT": "a",
    "RTFC_TAP_TOKEN_BELT": "b",
    "RTFC_TOKEN_GATE": "c",
    "RTFC_TAP_TOKEN_GATE": "d",
}


def test_example_config_loads() -> None:
    config = load(EXAMPLE, ENV)
    belt, gate = config.callers["belt"], config.callers["homelab-gate"]
    assert config.caller_for_token("a") is belt
    assert config.caller_for_token("nope") is None
    assert config.channel_for(belt) == 222222222222222222
    assert config.channel_for(gate) == config.fallback_channel
    assert config.may_approve(222222222222222222, 333333333333333333)
    assert not config.may_approve(222222222222222222, 1)
    assert not config.may_approve(555, 333333333333333333)  # unlisted channel: nobody


def test_missing_secret_is_an_error() -> None:
    with pytest.raises(ConfigError, match="RTFC_TOKEN_GATE"):
        load(EXAMPLE, {k: v for k, v in ENV.items() if k != "RTFC_TOKEN_GATE"})


def test_shared_token_is_an_error() -> None:
    with pytest.raises(ConfigError, match="share a token"):
        load(EXAMPLE, ENV | {"RTFC_TOKEN_GATE": "a"})


def write(tmp_path, approvers: str, people: str = "cyrus = 42") -> Path:
    path = tmp_path / "config.toml"
    path.write_text(
        f"fallback_channel = 1\n[people]\n{people}\n[[channels]]\nid = 1\napprovers = {approvers}\n"
    )
    return path


def test_approvers_can_be_names_or_ids(tmp_path) -> None:
    config = load(write(tmp_path, '["cyrus", 7]'), {})
    assert config.may_approve(1, 42) and config.may_approve(1, 7)
    assert not config.may_approve(1, 8)


def test_an_unknown_name_is_an_error_not_an_empty_list(tmp_path) -> None:
    with pytest.raises(ConfigError, match="'cyrsu' is not in \\[people\\]"):
        load(write(tmp_path, '["cyrsu"]'), {})


def test_a_person_must_be_a_number(tmp_path) -> None:
    with pytest.raises(ConfigError, match="people.cyrus"):
        load(write(tmp_path, '["cyrus"]', people='cyrus = "42"'), {})


def test_a_stray_top_level_line_is_an_error(tmp_path) -> None:
    path = tmp_path / "config.toml"
    path.write_text("fallback_channel = 1\ncyrus = 42\n")
    with pytest.raises(ConfigError, match="cyrus"):
        load(path, {})
