"""Temporary "detecting files" bar shown while files are arriving.

One message per burst of files: it updates while more arrive, shows the result,
then deletes itself. The files themselves stay remembered (see helper/session.py)."""
import asyncio
import logging
from contextlib import suppress

from pyrogram import Client

from helper.progress import human_size
from helper.session import sessions
from helper.ui import tl

log = logging.getLogger(__name__)
TICK = 1.2    # seconds between edits
QUIET = 2.5   # no new file for this long = burst finished
LINGER = 8    # how long the result stays before it is deleted
WIDTH = 10


def _bar(frame: int) -> str:
    """A 3-block light that sweeps along while scanning."""
    pos = frame % (WIDTH - 2)
    return "▐" + "░" * pos + "▓██" + "░" * (WIDTH - 3 - pos) + "▌"


class _Burst:
    def __init__(self) -> None:
        self.count = self.size = 0
        self.last = 0.0
        self.finished = False
        self.msg = None
        self.job: asyncio.Task | None = None


_bursts: dict[int, _Burst] = {}


def note(bot: Client, user_id: int, chat_id: int, size: int) -> None:
    """Call once for every file received."""
    burst = _bursts.get(user_id)
    if burst is None or burst.finished:
        cancel(user_id)
        burst = _bursts[user_id] = _Burst()
    burst.count += 1
    burst.size += size
    burst.last = asyncio.get_running_loop().time()
    if burst.job is None:
        burst.job = asyncio.create_task(_show(bot, user_id, chat_id, burst))


def cancel(user_id: int) -> None:
    """Remove the current bar at once."""
    burst = _bursts.pop(user_id, None)
    if burst is None:
        return
    if burst.job:
        burst.job.cancel()
    if burst.msg:
        cleanup = asyncio.create_task(_delete(burst.msg))
        _cleanups.add(cleanup)
        cleanup.add_done_callback(_cleanups.discard)


_cleanups: set[asyncio.Task] = set()


async def _delete(msg) -> None:
    with suppress(Exception):
        await msg.delete()


async def _show(bot: Client, user_id: int, chat_id: int, burst: _Burst) -> None:
    loop = asyncio.get_running_loop()
    frame = 0

    def scanning() -> str:
        return tl("<b>📥 Detecting files…</b>\n{bar} <b>{n}</b>", bar=_bar(frame), n=burst.count)

    try:
        burst.msg = await bot.send_message(chat_id, scanning())
        while True:
            while loop.time() - burst.last < QUIET:
                await asyncio.sleep(TICK)
                frame += 1
                with suppress(Exception):  # flood wait etc. is harmless here
                    await burst.msg.edit_text(scanning())
            seen = burst.count
            files = sessions.get(user_id).current_set()
            text = tl("<b>✅ New files: {new}</b>\n{bar}\n<b>Total Files:</b> {n}\n<b>Total Size:</b> {size}",
                      new=burst.count, bar="▐" + "█" * WIDTH + "▌", n=len(files),
                      size=human_size(sum(m.size for m in files)))
            with suppress(Exception):
                await burst.msg.edit_text(text)
            if burst.count == seen:  # nothing arrived while editing
                break
        burst.finished = True
        await asyncio.sleep(LINGER)
        await _delete(burst.msg)
        if _bursts.get(user_id) is burst:
            del _bursts[user_id]
    except asyncio.CancelledError:
        raise
    except Exception as e:
        log.warning("file detector failed: %s", e)
        if _bursts.get(user_id) is burst:
            del _bursts[user_id]
