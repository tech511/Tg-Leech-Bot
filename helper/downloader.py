"""MTProto download with live progress (no Bot API size limit; up to 2 GB)."""
from pathlib import Path

from pyrogram import Client

from helper.media import MediaInfo
from helper.progress import Progress
from helper.session import Cancelled, UserError


async def download(bot: Client, media: MediaInfo, dest: Path, progress: Progress) -> None:
    await progress.update(0, media.size, "Downloading", force=True)
    try:
        path = await bot.download_media(media.file_id, file_name=str(dest),
                                        progress=progress.callback(bot, "Downloading", media.size))
    except Exception:
        if progress.cancel is not None and progress.cancel.is_set():
            raise Cancelled()
        raise
    if progress.cancel is not None and progress.cancel.is_set():
        raise Cancelled()
    if not path:
        raise UserError("Download failed. Try sending the file again.")
    size = Path(path).stat().st_size
    await progress.update(size, size, "Downloading", force=True)
