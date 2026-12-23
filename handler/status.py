"""/status - overall progress of every running and queued task (refresh by button)."""
from contextlib import suppress

from pyrogram import Client, filters
from pyrogram.errors import MessageNotModified
from pyrogram.types import CallbackQuery, Message

from helper.access import OWNER
from helper.management import queue_of
from helper.ui import btn, kb, tiny, tl

WIDTH = 14
MAX_SHOWN = 15


def cyber_bar(done: int, total: int) -> str:
    filled = WIDTH * done // total if total else 0
    body = "█" * filled
    if 0 < filled < WIDTH:
        body = body[:-1] + "▓"  # glowing edge
    return "▐" + body.ljust(WIDTH, "░") + "▌"


def _block(number: int, task, running: bool) -> str:
    total, done = len(task.items), task.index
    text = tl("⚡ <b>TASK {n}</b> // {state}\n📡 {ch}\n{bar} <b>{pct}%</b>\n"
              "✅ Done: {done}/{total} ┊ ⏳ Left: {left}",
              n=f"{number:02d}", state=tiny("RUNNING" if running else "QUEUED"),
              ch=task.dest_title, bar=cyber_bar(done, total), pct=done * 100 // total,
              done=done, total=total, left=total - done)
    if task.failed:
        text += tl(" ┊ ❌ Failed: {f}", f=len(task.failed))
    return f"<blockquote>{text}</blockquote>"


def render(uid: int):
    queue = queue_of(uid)
    markup = kb([btn("Refresh", "st:refresh"), btn("Close", "st:close")])
    tasks = list(queue.tasks.values())  # in the order they were started
    if not tasks:
        return tiny("<b>🛰 System Status</b>") + "\n\n" + tiny("No active tasks."), markup
    total = sum(len(t.items) for t in tasks)
    done = sum(t.index for t in tasks)
    text = tl("<b>🛰 System Status</b>\n<b>Tasks:</b> {n} ┊ <b>Files:</b> {done}/{total}",
              n=len(tasks), done=done, total=total)
    text += "\n\n" + "\n".join(_block(i, t, t is queue.current)
                              for i, t in enumerate(tasks[:MAX_SHOWN], 1))
    if len(tasks) > MAX_SHOWN:
        text += "\n" + tl("…and {n} more", n=len(tasks) - MAX_SHOWN)
    return text, markup


@Client.on_message(filters.command("status") & filters.private & OWNER)
async def cmd_status(bot: Client, message: Message):
    text, markup = render(message.from_user.id)
    await message.reply(text, reply_markup=markup)


@Client.on_callback_query(filters.regex(r"^st:(refresh|close)$") & OWNER)
async def cb_status(bot: Client, call: CallbackQuery):
    if call.data == "st:close":
        await call.answer()
        with suppress(Exception):
            await call.message.delete()
        return
    text, markup = render(call.from_user.id)
    try:
        await call.message.edit_text(text, reply_markup=markup)
    except MessageNotModified:
        return await call.answer(tiny("Already up to date."))
    await call.answer(tiny("Updated."))
