"""MTProto download with live progress (no Bot API size limit; up to 2 GB).

Pyrogram may only LOG a network / Telegram error and still hand back an empty or
half file, so every download is checked against the real size and retried."""
import asyncio
import logging
from contextlib import suppress
from pathlib import Path

from pyrogram import Client
from pyrogram.errors import FloodWait

from helper.media import MediaInfo
from helper.progress import Progress
from helper.session import Cancelled, UserError

log = logging.getLogger(__name__)
RETRY_DELAYS = (5, 15, 30, 60)  # seconds; 5 attempts in total


async def _pause(seconds: float, progress: Progress) -> None:
    """Wait before a retry, but stop at once if the user cancels."""
    if progress.cancel is None:
        return await asyncio.sleep(seconds)
    with suppress(asyncio.TimeoutError):
        await asyncio.wait_for(progress.cancel.wait(), seconds)
    if progress.cancel.is_set():
        raise Cancelled()


async def download(bot: Client, media: MediaInfo, dest: Path, progress: Progress) -> None:
    attempts = len(RETRY_DELAYS) + 1
    for attempt in range(1, attempts + 1):
        dest.unlink(missing_ok=True)
        progress.reset()
        await progress.update(0, media.size, "Downloading", force=True)
        wait, path = 0, None
        try:
            path = await bot.download_media(
                media.file_id, file_name=str(dest),
                progress=progress.callback(bot, "Downloading", media.size))
        except FloodWait as e:
            wait = e.value
        except Exception as e:
            log.warning("download error (%s): %s", media.name, e)
        if progress.cancel is not None and progress.cancel.is_set():
            raise Cancelled()

        size = Path(path).stat().st_size if path and Path(path).exists() else 0
        if size and (not media.size or size == media.size):
            await progress.update(size, size, "Downloading", force=True)
            return
        log.warning("download incomplete (%s): %s of %s bytes, attempt %s/%s",
                    media.name, size, media.size, attempt, attempts)
        if attempt < attempts:
            await _pause(max(wait, RETRY_DELAYS[attempt - 1]), progress)
    raise UserError(f"Download failed after {attempts} attempts (Telegram timeout or network). "
                    "Send the file again later.")
