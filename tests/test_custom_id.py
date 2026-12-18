import pytest

from rtfc.config import CALLER_NAME
from rtfc.custom_id import DISCORD_LIMIT, ButtonRef, decode, encode


def test_round_trip() -> None:
    custom_id = encode("belt", "req-42", "9c1e" + "a" * 60, "approve_once")
    assert decode(custom_id) == ButtonRef("belt", "req-42", "9c1e" + "a" * 8, "approve_once")


def test_longest_allowed_fields_fit_discords_limit() -> None:
    caller = "c" * 16
    assert CALLER_NAME.fullmatch(caller)
    assert len(encode(caller, "r" * 40, "f" * 128, "a" * 24)) <= DISCORD_LIMIT


def test_colon_in_a_field_is_refused() -> None:
    with pytest.raises(ValueError):
        encode("belt", "req:42", "f" * 64, "deny")


@pytest.mark.parametrize(
    "foreign", ["", "persistent_view:1", "v2:belt:r:abc:deny", "v1:belt::abc:deny"]
)
def test_decode_ignores_what_it_did_not_write(foreign: str) -> None:
    assert decode(foreign) is None
