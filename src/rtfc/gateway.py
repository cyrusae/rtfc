"""The Discord side: posts and edits cards, and receives taps.

Connects outward to Discord's gateway. Needs no privileged intents: button taps
are delivered to the bot whatever its intents are. In each linked channel the
bot needs View Channel, Send Messages, Embed Links, Read Message History,
Create Public Threads and Send Messages in Threads.

NOT YET RUN AGAINST DISCORD. Everything else in the package is covered by
tests through the Messenger seam; this file is the part to exercise first.
"""

import logging

import discord
import httpx2 as httpx

from . import telemetry
from .config import Config
from .contract import Posted
from .messenger import ButtonSpec, MessageNotFound
from .taps import Refusal, check_tap, forward_tap

log = logging.getLogger(__name__)

_NO_MENTIONS = discord.AllowedMentions.none()
_THREAD_ALREADY_EXISTS = 160004  # Discord's error code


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


def _embed(footer: str, owner_mark: str) -> discord.Embed:
    return discord.Embed(description=footer).set_footer(text=owner_mark)


class Gateway(discord.Client):
    """Implements messenger.Messenger."""

    def __init__(self, config: Config, http: httpx.AsyncClient) -> None:
        super().__init__(intents=discord.Intents.none(), allowed_mentions=_NO_MENTIONS)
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
        footer: str,
        buttons: list[ButtonSpec],
        overflow: list[str],
    ) -> Posted:
        channel = self.get_partial_messageable(channel_id)
        kwargs = {"view": view} if (view := _view(buttons)) else {}
        message = await channel.send(
            content=content, embed=_embed(footer, _owner_mark(caller, request_id)), **kwargs
        )
        thread_id = None
        if overflow:
            thread = await message.create_thread(name=f"{request_id} details"[:100])
            for chunk in overflow:
                await thread.send(chunk)
            thread_id = str(thread.id)
        return Posted(channel_id=str(channel_id), message_id=str(message.id), thread_id=thread_id)

    async def edit(
        self,
        channel_id: int,
        message_id: int,
        *,
        caller: str,
        footer: str,
        buttons: list[ButtonSpec] | None,
    ) -> None:
        message, mark = await self._own_card(channel_id, message_id, caller)
        kwargs = {} if buttons is None else {"view": _view(buttons)}
        await message.edit(embed=_embed(footer, mark), **kwargs)

    async def append_thread(
        self, channel_id: int, message_id: int, *, caller: str, messages: list[str]
    ) -> str:
        message, mark = await self._own_card(channel_id, message_id, caller)
        thread = message.thread
        if thread is None:
            request_id = mark.removeprefix(_owner_mark(caller))
            try:
                thread = await message.create_thread(name=f"{request_id} details"[:100])
            except discord.HTTPException as error:
                if error.code != _THREAD_ALREADY_EXISTS:
                    raise
                # A thread started from a message has that message's ID.
                thread = self.get_partial_messageable(
                    message_id, type=discord.ChannelType.public_thread
                )
        for text in messages:
            await thread.send(text)
        return str(thread.id)

    async def _own_card(
        self, channel_id: int, message_id: int, caller: str
    ) -> tuple[discord.Message, str]:
        """The message and its owner mark, if it is one of this caller's cards."""
        try:
            message = await self.get_partial_messageable(channel_id).fetch_message(message_id)
        except (discord.NotFound, discord.Forbidden) as error:
            raise MessageNotFound(message_id) from error
        mark = (message.embeds[0].footer.text if message.embeds else None) or ""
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
        mark = (
            message.embeds[0].footer.text
            if message.embeds
            else _owner_mark(checked.caller.name, checked.ref.request_id)
        )
        kwargs = {} if result.buttons is None else {"view": _view(result.buttons)}
        await interaction.edit_original_response(embed=_embed(result.footer, mark), **kwargs)
