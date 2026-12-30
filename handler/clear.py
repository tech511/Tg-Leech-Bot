"""/clear - forget the remembered files, except those a task is still using."""
from pyrogram import Client, filters
from pyrogram.types import Message

from helper import detector
from helper.access import OWNER
from helper.management import queue_of
from helper.session import sessions
from helper.ui import tl


@Client.on_message(filters.command("clear") & filters.private & OWNER)
async def cmd_clear(bot: Client, message: Message):
    uid = message.from_user.id
    session, queue = sessions.get(uid), queue_of(uid)
    count = session.forget_all(keep=queue.claimed())  # running / paused / queued tasks
    detector.cancel(uid)
    for draft_id in list(queue.drafts):  # unstarted panels point at forgotten files
        queue.drop_draft(draft_id)
    await session.fsm.clear()
    text = tl("<b>🧹 Cleared {n} files from memory.</b>", n=count)
    if queue.busy:
        text += "\n\n" + tl("Kept {n} files that belong to your active tasks.", n=len(session.buffer))
    await message.reply(text)
