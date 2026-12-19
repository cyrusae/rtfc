"""Config: callers, channels, approvers. The bot's only persistent state.

The file holds no secrets. Each caller names the environment variables its two
tokens live in, and those are read once at load.
"""

import hmac
import os
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

# Short and colon-free so it fits in a button's custom_id.
CALLER_NAME = re.compile(r"^[a-z0-9-]{1,16}$")


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Caller:
    name: str
    token: str  # the caller presents this to the bot
    channel: int | None = None
    tap_url: str | None = None
    tap_token: str | None = None  # the bot presents this to the caller with a tap


@dataclass(frozen=True)
class Config:
    fallback_channel: int
    callers: Mapping[str, Caller]
    approvers: Mapping[int, frozenset[int]]  # channel ID -> Discord user IDs

    def caller_for_token(self, token: str) -> Caller | None:
        presented = token.encode()
        found = None
        for caller in self.callers.values():  # no early exit: constant-time over callers
            if hmac.compare_digest(presented, caller.token.encode()):
                found = caller
        return found

    def channel_for(self, caller: Caller) -> int:
        """A known caller with no channel mapped goes to the fallback channel."""
        return caller.channel if caller.channel is not None else self.fallback_channel

    def approvers_in(self, channel_id: int) -> list[int]:
        return sorted(self.approvers.get(channel_id, ()))

    def may_approve(self, channel_id: int, user_id: int) -> bool:
        return user_id in self.approvers.get(channel_id, frozenset())


def load(path: str | Path, env: Mapping[str, str] = os.environ) -> Config:
    raw = tomllib.loads(Path(path).read_text())
    # A misplaced line must not be ignored: it is probably meant to grant something.
    if unknown := set(raw) - {"fallback_channel", "people", "callers", "channels"}:
        raise ConfigError(
            f"unknown top-level setting {sorted(unknown)}; names for user IDs go under [people]"
        )

    def secret(caller: str, key: str, table: dict) -> str:
        variable = table.get(key)
        if not variable:
            raise ConfigError(f"caller {caller!r}: {key} is required")
        value = env.get(variable)
        if not value:
            raise ConfigError(f"caller {caller!r}: environment variable {variable} is not set")
        return value

    callers = {}
    for name, table in raw.get("callers", {}).items():
        if not CALLER_NAME.fullmatch(name):
            raise ConfigError(f"caller name {name!r} must match {CALLER_NAME.pattern}")
        tap_url = table.get("tap_url")
        callers[name] = Caller(
            name=name,
            token=secret(name, "token_env", table),
            channel=table.get("channel"),
            tap_url=tap_url,
            tap_token=secret(name, "tap_token_env", table) if tap_url else None,
        )
    tokens = [caller.token for caller in callers.values()]
    if len(set(tokens)) != len(tokens):
        raise ConfigError("two callers share a token")
    if "fallback_channel" not in raw:
        raise ConfigError("fallback_channel is required")

    people = raw.get("people", {})
    for name, user_id in people.items():
        if not isinstance(user_id, int) or isinstance(user_id, bool):
            raise ConfigError(f"people.{name} must be a Discord user ID (a number)")

    def approver(entry: object, channel: int) -> int:
        """An approver is a name from [people] or a bare Discord user ID."""
        if isinstance(entry, str):
            if entry not in people:
                raise ConfigError(f"channel {channel}: approver {entry!r} is not in [people]")
            return people[entry]
        if isinstance(entry, int) and not isinstance(entry, bool):
            return entry
        raise ConfigError(f"channel {channel}: approver {entry!r} must be a name or a user ID")

    return Config(
        fallback_channel=raw["fallback_channel"],
        callers=callers,
        approvers={
            c["id"]: frozenset(approver(entry, c["id"]) for entry in c.get("approvers", []))
            for c in raw.get("channels", [])
        },
    )
