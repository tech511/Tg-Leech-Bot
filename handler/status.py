"""/status - progress of every task, with "finish first" and cancel buttons."""
from contextlib import suppress

from pyrogram import Client, filters
from pyrogram.errors import MessageNotModified
from pyrogram.types import CallbackQuery, Message

import config
from helper.access import OWNER
from helper.management import queue_of
from helper.progress import human_size
from helper.session import gate
from helper.ui import btn, kb, tiny, tl

WIDTH = 14
MAX_SHOWN = 15


def cyber_bar(done: int, total: int) -> str:
    filled = WIDTH * done // total if total else 0
    body = "█" * filled
    if 0 < filled < WIDTH:
        body = body[:-1] + "▓"  # glowing edge
    return "▐" + body.ljust(WIDTH, "░") + "▌"


def _block(number: int, task) -> str:
    total, done = len(task.items), task.index
    state = tiny("RUNNING" if task.running else "QUEUED")
    if task.priority:
        state += " ⭐ " + tiny("FIRST")
    text = tl("⚡ <b>TASK {n}</b> // {state}\n📡 {ch}\n{bar} <b>{pct}%</b>\n"
              "✅ Done: {done}/{total} ┊ ⏳ Left: {left}",
              n=f"{number:02d}", state=state, ch=task.dest_title,
              bar=cyber_bar(done, total), pct=done * 100 // total,
              done=done, total=total, left=total - done)
    if task.failed:
        text += tl(" ┊ ❌ Failed: {f}", f=len(task.failed))
    if task.running:
        text += "\n" + tl("📦 Current file: {s}", s=human_size(task.current_size))
    return f"<blockquote>{text}</blockquote>"


def render(uid: int, confirm: int = 0):
    """confirm = id of a task waiting for "really cancel?"."""
    tasks = list(queue_of(uid).tasks.values())  # in the order they were started
    bottom = [btn("Refresh", "st:refresh"), btn("Close", "st:close")]
    if not tasks:
        return tiny("<b>🛰 System Status</b>") + "\n\n" + tiny("No active tasks."), kb(bottom)
    total = sum(len(t.items) for t in tasks)
    done = sum(t.index for t in tasks)
    text = tl("<b>🛰 System Status</b>\n<b>Tasks:</b> {n} ┊ <b>Files:</b> {done}/{total}\n"
              "<b>Working now:</b> {k} ┊ {used} of {limit} MB",
              n=len(tasks), done=done, total=total, k=gate.running,
              used=gate.used // config.MB, limit=config.PARALLEL_LIMIT_MB)
    text += "\n\n" + "\n".join(_block(i, t) for i, t in enumerate(tasks[:MAX_SHOWN], 1))
    if len(tasks) > MAX_SHOWN:
        text += "\n" + tl("…and {n} more", n=len(tasks) - MAX_SHOWN)
    rows = []
    for i, t in enumerate(tasks[:MAX_SHOWN], 1):
        if t.id == confirm:
            rows.append([btn(f"Yes, cancel #{i}", f"st:yes:{t.id}"), btn("Keep it", "st:refresh")])
        else:
            first = f"✅ #{i} is first" if t.priority else f"⭐ #{i} first"
            rows.append([btn(first, f"st:first:{t.id}"), btn(f"✖ Cancel #{i}", f"st:ask:{t.id}")])
    return text, kb(*rows, bottom)


@Client.on_message(filters.command("status") & filters.private & OWNER)
async def cmd_status(bot: Client, message: Message):
    text, markup = render(message.from_user.id)
    await message.reply(text, reply_markup=markup)


@Client.on_callback_query(filters.regex(r"^st:(refresh|close|(first|ask|yes):\d+)$") & OWNER)
async def cb_status(bot: Client, call: CallbackQuery):
    uid = call.from_user.id
    _, action, *arg = call.data.split(":")
    if action == "close":
        await call.answer()
        with suppress(Exception):
            await call.message.delete()
        return
    queue, note, confirm = queue_of(uid), "Updated.", 0
    if action == "first":
        value = queue.set_priority(int(arg[0]))
        note = ("That task has ended." if value is None
                else "This task goes first." if value else "Normal order again.")
    elif action == "ask":
        confirm, note = int(arg[0]), "Tap again to confirm."
    elif action == "yes":
        found = await queue.cancel(bot, int(arg[0]))
        note = "Cancelling…" if found else "That task has ended."
    await call.answer(tiny(note))
    text, markup = render(uid, confirm)
    with suppress(MessageNotModified):
        await call.message.edit_text(text, reply_markup=markup)
