"""A button's custom_id carries everything needed to route a tap.

The bot keeps no per-request state, so a tap on an old message after any number
of restarts still names its request: caller, request ID, hash prefix, action.
The ID says which request; the hash says which content the human was looking at.
"""

from dataclasses import dataclass

VERSION = "v1"
HASH_PREFIX_CHARS = 12
DISCORD_LIMIT = 100


@dataclass(frozen=True)
class ButtonRef:
    caller: str
    request_id: str
    hash_prefix: str
    action: str


def hash_prefix(content_hash: str) -> str:
    return content_hash[:HASH_PREFIX_CHARS]


def encode(caller: str, request_id: str, content_hash: str, action: str) -> str:
    parts = (VERSION, caller, request_id, hash_prefix(content_hash), action)
    if any(":" in part for part in parts):
        raise ValueError("custom_id fields may not contain ':'")
    encoded = ":".join(parts)
    if len(encoded) > DISCORD_LIMIT:
        raise ValueError(f"custom_id is {len(encoded)} characters; Discord allows {DISCORD_LIMIT}")
    return encoded


def decode(custom_id: str) -> ButtonRef | None:
    """None for anything this bot did not write."""
    parts = custom_id.split(":")
    if len(parts) != 5 or parts[0] != VERSION or not all(parts):
        return None
    return ButtonRef(*parts[1:])
