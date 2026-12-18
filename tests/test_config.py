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
