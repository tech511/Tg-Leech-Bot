"""A message stored as plain data and sent again later as a NEW message, so it never
carries a "Forwarded from" tag. Keeps text formatting, text links and URL buttons."""
import asyncio

from pyrogram import Client
from pyrogram.enums import MessageEntityType, ParseMode
from pyrogram.errors import FloodWait
from pyrogram.types import (InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions,
                            Message, MessageEntity)

# kind -> send method
_MEDIA = {"photo": "send_photo", "video": "send_video", "animation": "send_animation",
          "document": "send_document", "audio": "send_audio", "voice": "send_voice"}
_ENTITY_FIELDS = ("url", "language", "custom_emoji_id")


def capture(message: Message) -> dict:
    """Raises ValueError with a message that is safe to show."""
    if getattr(message, "media_group_id", None):
        raise ValueError("Albums are not supported. Send one photo or video per post.")
    text = message.text or message.caption or ""
    data = {"kind": "", "file_id": "", "text": str(text), "entities": [], "buttons": [],
            "preview": bool(getattr(message, "web_page", None))}
    if getattr(message, "sticker", None):
        data.update(kind="sticker", file_id=message.sticker.file_id)
    else:
        for kind in _MEDIA:
            media = getattr(message, kind, None)
            if media:
                data.update(kind=kind, file_id=media.file_id)
                break
        else:
            if not message.text:
                raise ValueError("That kind of message is not supported.")
            data["kind"] = "text"
    for e in message.entities or message.caption_entities or []:
        if e.type.name == "TEXT_MENTION":  # points at a user, can't be stored
            continue
        item = {"type": e.type.name, "offset": e.offset, "length": e.length}
        item.update({f: getattr(e, f) for f in _ENTITY_FIELDS if getattr(e, f, None)})
        data["entities"].append(item)
    markup = message.reply_markup
    for row in getattr(markup, "inline_keyboard", None) or []:
        buttons = [[b.text, b.url] for b in row if getattr(b, "url", None)]
        if buttons:
            data["buttons"].append(buttons)
    return data


def describe(data: dict) -> str:
    """One short line for lists."""
    words = " ".join(data["text"].split())
    label = data["kind"].title()
    return f"{label}: {words[:30]}" if words else label


async def send(bot: Client, chat_id: int, data: dict) -> None:
    """Send a captured message. Raises on failure (after one flood wait retry)."""
    markup = InlineKeyboardMarkup(
        [[InlineKeyboardButton(n, url=u) for n, u in row] for row in data["buttons"]]
    ) if data["buttons"] else None
    entities = [MessageEntity(type=MessageEntityType[e["type"]], offset=e["offset"],
                              length=e["length"], **{f: e[f] for f in _ENTITY_FIELDS if f in e})
                for e in data["entities"]]
    for attempt in (1, 2):
        try:
            if data["kind"] == "sticker":
                await bot.send_sticker(chat_id, data["file_id"], reply_markup=markup)
            elif data["kind"] == "text":
                extra = {"entities": entities} if entities else {"parse_mode": ParseMode.DISABLED}
                if not data["preview"]:
                    extra["link_preview_options"] = LinkPreviewOptions(is_disabled=True)
                await bot.send_message(chat_id, data["text"], reply_markup=markup, **extra)
            else:
                extra = ({"caption_entities": entities} if entities
                         else {"parse_mode": ParseMode.DISABLED})
                await getattr(bot, _MEDIA[data["kind"]])(
                    chat_id, data["file_id"], caption=data["text"], reply_markup=markup, **extra)
            return
        except FloodWait as e:
            if attempt == 2 or e.value > 90:
                raise
            await asyncio.sleep(e.value + 1)
