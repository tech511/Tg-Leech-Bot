"""Reliable deletion of the temporary progress message in target channels.

Every such message is written to the database when it is sent and removed only
after Telegram confirms it is gone, so leftovers are retried later / after a restart."""
import asyncio
import logging

from pyrogram import Client
from pyrogram.errors import FloodWait

from database.setting_info import db

log = logging.getLogger(__name__)
ATTEMPTS = 5
MAX_FLOOD_WAIT = 90  # longer waits are left for a later sweep
_ACTIVE: set[tuple[int, int]] = set()  # progress messages of files still in work


async def track(chat_id: int, msg_id: int) -> None:
    _ACTIVE.add((chat_id, msg_id))
    try:
        await db.add_progress(chat_id, msg_id)
    except Exception as e:  # a database hiccup must not fail the upload
        log.warning("could not save progress message: %s", e)


async def _forget(chat_id: int, msg_id: int) -> None:
    try:
        await db.del_progress(chat_id, msg_id)
    except Exception as e:
        log.warning("could not forget progress message: %s", e)


async def delete_progress(bot: Client, chat_id: int, msg_id: int,
                          attempts: int = ATTEMPTS) -> bool:
    _ACTIVE.discard((chat_id, msg_id))  # its file is finished
    for attempt in range(1, attempts + 1):
        try:
            gone = bool(await bot.delete_messages(chat_id, msg_id))
            if not gone:  # nothing was deleted: already gone, or refused?
                gone = bool((await bot.get_messages(chat_id, msg_id)).empty)
            if gone:
                await _forget(chat_id, msg_id)
                return True
            wait = 2 * attempt
        except FloodWait as e:
            if e.value > MAX_FLOOD_WAIT:
                break
            wait = e.value + 1
        except Exception as e:
            log.warning("delete progress %s/%s failed: %s", chat_id, msg_id, e)
            wait = 2 * attempt
        if attempt < attempts:
            await asyncio.sleep(wait)
    log.warning("progress message %s/%s is still there; will retry later", chat_id, msg_id)
    return False


async def sweep(bot: Client) -> None:
    """Delete leftovers, never the message of a file that is still being processed."""
    try:
        for chat_id, msg_id in await db.list_progress():
            if (chat_id, msg_id) not in _ACTIVE:
                await delete_progress(bot, chat_id, msg_id, attempts=1)
    except Exception as e:
        log.warning("progress sweep failed: %s", e)
