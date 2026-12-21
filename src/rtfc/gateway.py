"""The Discord side: posts and edits cards, and receives taps.

Connects outward to Discord's gateway. Needs no privileged intents: button taps
are delivered to the bot whatever its intents are. In each linked channel the
bot needs View Channel, Send Messages, Embed Links, Read Message History,
Create Public Threads and Send Messages in Threads.

This file has no unit tests: everything else is tested through the Messenger
seam, and this is checked by running it against Discord (README, "Status").
"""

import logging
import ssl

import aiohttp
import discord
import httpx2 as httpx
import truststore

from . import telemetry
from .config import Config
from .contract import Posted
from .messenger import ButtonSpec, MessageNotFound
from .render import Footer
from .taps import Refusal, check_tap, forward_tap

log = logging.getLogger(__name__)

_NO_MENTIONS = discord.AllowedMentions.none()
_THREAD_ALREADY_EXISTS = 160004  # Discord's error code
_THREAD_ARCHIVE_MINUTES = 10080  # a week, the longest Discord allows


def _view(buttons: list[ButtonSpec]) -> discord.ui.View | None:
    if not buttons:
        return None
    view = discord.ui.View(timeout=None)
    for spec in buttons:
        view.add_item(
            discord.ui.Button(
                label=spec.label, style=discord.ButtonStyle[spec.style], custom_id=spec.custom_id
            )
        )
    # Taps are handled in on_interaction from the custom_id alone, so discord.py
    # does not need to keep this view around waiting for them.
    view.stop()
    return view


def _owner_mark(caller: str, request_id: str = "") -> str:
    """Embed footer text. It is how edit() tells whose card a message is."""
    return f"{caller} · {request_id}"


_COLOUR = {
    "pending": 0xF0B232,  # amber: waiting on a tap
    "good": 0x23A55A,
    "bad": 0xF23F43,
    "warn": 0xE67E22,
    "neutral": 0x80848E,
}


def _embed(aside: str | None, footer: Footer, owner_mark: str, tone: str) -> discord.Embed:
    """Agent-written text, then the status as a field under it."""
    embed = discord.Embed(description=aside, colour=_COLOUR[tone])
    embed.add_field(name=footer.status, value=footer.text, inline=False)
    return embed.set_footer(text=owner_mark)


def _card_embed(message: discord.Message) -> discord.Embed | None:
    """The embed the bot put on a card: the one with an owner mark. Chosen by
    that and not by position, in case Discord has added a link preview."""
    for embed in message.embeds:
        if embed.type == "rich" and embed.footer.text and " · " in embed.footer.text:
            return embed
    return None


def _aside(message: discord.Message) -> str | None:
    """The agent-written text already on a card, to carry over a status change."""
    embed = _card_embed(message)
    return embed.description if embed else None


class Gateway(discord.Client):
    """Implements messenger.Messenger."""

    def __init__(self, config: Config, http: httpx.AsyncClient) -> None:
        # Verify Discord's certificate against the operating system's trust store.
        # A Python that ships without CA certificates (uv's builds on macOS)
        # otherwise cannot connect at all. httpx2 does the same for calls to callers.
        trust = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        super().__init__(
            intents=discord.Intents.none(),
            allowed_mentions=_NO_MENTIONS,
            connector=aiohttp.TCPConnector(ssl=trust),
        )
        self.config = config
        self.caller_http = http

    def ready(self) -> bool:
        return self.is_ready() and not self.is_closed()

    async def post(
        self,
        channel_id: int,
        *,
        caller: str,
        request_id: str,
        content: str,
        nonce: str,
        reply_to: int | None,
        mention: list[int],
        aside: str | None,
        footer: Footer,
        tone: str,
        buttons: list[ButtonSpec],
        overflow: list[str],
    ) -> Posted:
        channel = self.get_partial_messageable(channel_id)
        kwargs = {"view": view} if (view := _view(buttons)) else {}
        if reply_to is not None:
            await self._own_card(channel_id, reply_to, caller)
            kwargs["reference"] = discord.MessageReference(
                message_id=reply_to, channel_id=channel_id, fail_if_not_exists=False
            )
        message = await channel.send(
            content=content,
            # discord.py asks Discord to enforce the nonce: a second message from
            # the bot with the same one, within a few minutes, is not created and
            # the first is returned instead.
            nonce=nonce,
            # Only the approvers the bot chose can be pinged, whatever the text says.
            allowed_mentions=discord.AllowedMentions(
                everyone=False,
                roles=False,
                replied_user=False,
                users=[discord.Object(id=u) for u in mention],
            ),
            embed=_embed(aside, footer, _owner_mark(caller, request_id), tone),
            **kwargs,
        )
        thread_id = None
        if message.flags.has_thread:
            # A retry of a card that already has its thread: do not post it twice.
            thread_id = str(message.id)
        elif overflow:
            try:
                thread_id = await self._send_in_thread(channel_id, message.id, request_id, overflow)
            except Exception:
                # A card whose reasons did not arrive must not stay up with live
                # buttons while the caller is told the ask failed.
                try:
                    await message.delete()
                except discord.HTTPException:
                    log.exception("could not remove the incomplete card %s", message.id)
                raise
        return Posted(channel_id=str(channel_id), message_id=str(message.id), thread_id=thread_id)

    async def edit(
        self,
        channel_id: int,
        message_id: int,
        *,
        caller: str,
        footer: Footer,
        tone: str,
        buttons: list[ButtonSpec] | None,
    ) -> None:
        message, mark = await self._own_card(channel_id, message_id, caller)
        kwargs = {} if buttons is None else {"view": _view(buttons)}
        await message.edit(embed=_embed(_aside(message), footer, mark, tone), **kwargs)

    async def append_thread(
        self, channel_id: int, message_id: int, *, caller: str, messages: list[str]
    ) -> str:
        _, mark = await self._own_card(channel_id, message_id, caller)
        request_id = mark.removeprefix(_owner_mark(caller))
        return await self._send_in_thread(channel_id, message_id, request_id, messages)

    async def _send_in_thread(
        self, channel_id: int, message_id: int, request_id: str, messages: list[str]
    ) -> str:
        """Send in the card's thread, starting it if there is none. A thread started
        from a message has that message's ID, so no lookup or stored ID is needed.
        Goes through discord.py's HTTP layer: its Message.create_thread wants guild
        data, which a bot with no intents never has."""
        thread = self.get_partial_messageable(message_id, type=discord.ChannelType.public_thread)
        first, *rest = messages
        try:
            await thread.send(first)
        except discord.NotFound:
            try:
                await self.http.start_thread_with_message(
                    channel_id,
                    message_id,
                    name=f"{request_id} details"[:100],
                    auto_archive_duration=_THREAD_ARCHIVE_MINUTES,
                )
            except discord.HTTPException as error:
                if error.code != _THREAD_ALREADY_EXISTS:  # lost a race with another post
                    raise
            await thread.send(first)
        for text in rest:
            await thread.send(text)
        return str(message_id)

    async def _own_card(
        self, channel_id: int, message_id: int, caller: str
    ) -> tuple[discord.Message, str]:
        """The message and its owner mark, if it is one of this caller's cards."""
        try:
            message = await self.get_partial_messageable(channel_id).fetch_message(message_id)
        except (discord.NotFound, discord.Forbidden) as error:
            raise MessageNotFound(message_id) from error
        embed = _card_embed(message)
        mark = embed.footer.text if embed else ""
        if message.author.id != self.user.id or not mark.startswith(_owner_mark(caller)):
            raise MessageNotFound(message_id)
        return message, mark

    async def post_plain(self, channel_id: int, text: str) -> None:
        await self.get_partial_messageable(channel_id).send(text)

    async def on_ready(self) -> None:
        log.info("connected to Discord as %s", self.user)

    async def on_interaction(self, interaction: discord.Interaction) -> None:
        if interaction.type is not discord.InteractionType.component:
            return
        with telemetry.tap_span(interaction.channel_id, interaction.user.id):
            await self._handle_tap(interaction)

    async def _handle_tap(self, interaction: discord.Interaction) -> None:
        custom_id = (interaction.data or {}).get("custom_id", "")
        user, message = interaction.user, interaction.message
        checked = check_tap(self.config, custom_id, interaction.channel_id, user.id)
        if isinstance(checked, Refusal):
            await interaction.response.send_message(checked.message, ephemeral=True)
            return

        # Acknowledge within Discord's ~3 seconds, then ask the caller. The card
        # changes only once the caller has answered.
        await interaction.response.defer()
        result = await forward_tap(
            self.caller_http,
            checked,
            user_id=user.id,
            user_name=user.display_name,
            tapped_at=interaction.created_at,
            channel_id=interaction.channel_id,
            message_id=message.id,
        )
        embed = _card_embed(message)
        mark = (
            embed.footer.text if embed else _owner_mark(checked.caller.name, checked.ref.request_id)
        )
        kwargs = {} if result.buttons is None else {"view": _view(result.buttons)}
        await interaction.edit_original_response(
            embed=_embed(_aside(message), result.footer, mark, result.tone), **kwargs
        )
