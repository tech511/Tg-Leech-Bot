"""UI helpers: tiny small-caps text style, button builders, photo/text panels."""
import html
import logging
import re

from pyrogram import Client
from pyrogram.errors import MessageNotModified, RPCError
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

log = logging.getLogger(__name__)

_TABLE = str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
    "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡxʏᴢ" * 2,
)
# Parts that must stay untouched: HTML tags, entities, {placeholders}, URLs, /commands
_KEEP = re.compile(r"(<[^>]+>|&#?\w+;|\{[^}]*\}|https?://\S+|(?<!\w)/[a-z_]+)")


def tiny(text: str) -> str:
    parts = _KEEP.split(text)
    return "".join(p if i % 2 else p.translate(_TABLE) for i, p in enumerate(parts))


def tl(template: str, **vals) -> str:
    """tiny() the template, then fill {placeholders} with HTML-escaped values."""
    return tiny(template).format(**{k: html.escape(str(v)) for k, v in vals.items()})


def btn(text: str, data: str | None = None, url: str | None = None) -> InlineKeyboardButton:
    return InlineKeyboardButton(tiny(text), callback_data=data, url=url)


def kb(*rows) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([list(r) for r in rows])


def cancel_kb() -> InlineKeyboardMarkup:
    return kb([btn("Cancel", "task:cancel")])


async def send_panel(bot: Client, chat_id: int, text: str, markup, image: str | None = None):
    """Photo panel when an image is configured (URL / file_id / path), otherwise text."""
    if image:
        try:
            return await bot.send_photo(chat_id, image, caption=text, reply_markup=markup)
        except RPCError as e:
            log.warning("Panel image failed (%s) - falling back to text", e)
    return await bot.send_message(chat_id, text, reply_markup=markup)


async def edit_panel(bot: Client, chat_id: int, message_id: int, text: str, markup, photo: bool) -> None:
    try:
        if photo:
            await bot.edit_message_caption(chat_id, message_id, text, reply_markup=markup)
        else:
            await bot.edit_message_text(chat_id, message_id, text, reply_markup=markup)
    except MessageNotModified:
        pass
