"""MTProto upload with live progress. The size Telegram received is checked, so a
broken upload is removed and sent once more instead of staying in the channel."""
import asyncio
import logging
from contextlib import suppress
from pathlib import Path

from pyrogram import Client

from helper.progress import Progress
from helper.session import UserError

log = logging.getLogger(__name__)


async def upload(bot: Client, chat_id: int, path: Path, *, kind: str, caption: str,
                 thumb: Path | None, info: dict, progress: Progress,
                 cancel: asyncio.Event | None = None):
    size = path.stat().st_size
    for _ in range(2):
        progress.reset()
        sent = await _send(bot, chat_id, path, kind=kind, caption=caption, thumb=thumb,
                           info=info, progress=progress)
        if cancel is not None and cancel.is_set():
            return sent
        media = sent and (sent.video or sent.document or sent.audio or sent.animation)
        if media and (media.file_size in (None, size)):
            return sent
        log.warning("upload check failed for %s", path.name)
        if sent:
            with suppress(Exception):
                await bot.delete_messages(chat_id, sent.id)
    raise UserError("Upload was incomplete twice. Please try this file again.")


async def _send(bot: Client, chat_id: int, path: Path, *, kind: str, caption: str,
                thumb: Path | None, info: dict, progress: Progress):
    cb = progress.callback(bot, "Uploading")
    thumb_path = str(thumb) if thumb else None
    duration = int(info.get("duration") or 0)
    if kind == "video":
        return await bot.send_video(
            chat_id, str(path), caption=caption, thumb=thumb_path, duration=duration,
            width=info.get("width") or 0, height=info.get("height") or 0,
            supports_streaming=True, progress=cb)
    if kind == "audio":
        return await bot.send_audio(chat_id, str(path), caption=caption, thumb=thumb_path,
                                    duration=duration, progress=cb)
    return await bot.send_document(chat_id, str(path), caption=caption, thumb=thumb_path,
                                   force_document=True, progress=cb)
