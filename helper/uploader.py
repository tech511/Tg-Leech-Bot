"""MTProto upload with live progress."""
from pathlib import Path

from pyrogram import Client

from helper.progress import Progress


async def upload(bot: Client, chat_id: int, path: Path, *, kind: str, caption: str,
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
