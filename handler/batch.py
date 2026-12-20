"""/batch - send many files, reply to the FIRST one with /batch, then Start.
Files are downloaded, customised and uploaded one by one."""
from contextlib import suppress

from pyrogram import Client, filters
from pyrogram.types import CallbackQuery, Message

import config
from helper.access import NO_STATE, OWNER
from helper.media import extract_media
from helper.pipeline import run_one
from helper.progress import human_size, human_time
from helper.session import Session, sessions
from helper.ui import btn, cancel_kb, kb, tiny, tl


def _summary_text(items) -> str:
    return tl("<b>📦 Batch Ready</b>\n\n<b>Total Files:</b> {n}\n<b>Total Size:</b> {size}\n\n"
              "Press Start to process the files one by one.",
              n=len(items), size=human_size(sum(m.size for m in items)))


def _summary_kb():
    return kb([btn("Start", "batch:start"), btn("Setting", "batch:settings")],
              [btn("Cancel", "batch:cancel")])


async def send_summary(bot: Client, chat_id: int, session: Session) -> None:
    msg = await bot.send_message(chat_id, _summary_text(session.batch), reply_markup=_summary_kb())
    session.batch_msg_id = msg.id


# Remembers every media message the user sends, so /batch can find them later.
@Client.on_message(filters.private & OWNER & NO_STATE & (filters.video | filters.document | filters.audio | filters.animation), group=2)
async def collect(bot: Client, message: Message):
    media = extract_media(message)
    if media is None:
        return
    sessions.get(message.from_user.id).remember(media)
    with suppress(Exception):
        await message.react("👍")


@Client.on_message(filters.command("batch") & filters.private & OWNER)
async def cmd_batch(bot: Client, message: Message):
    session = sessions.get(message.from_user.id)
    first = message.reply_to_message
    if first is None or extract_media(first) is None:
        return await message.reply(tiny("Send your files first, then reply to the first file with /batch."))
    if session.lock.locked():
        return await message.reply(tiny("⏳ Another task is running. Wait for it or cancel it."))

    session.remember(extract_media(first))  # in case the bot restarted after it was sent
    items = [m for mid, m in sorted(session.buffer.items()) if mid >= first.id]
    if len(items) > config.MAX_BATCH_FILES:
        items = items[: config.MAX_BATCH_FILES]
    session.batch = items
    await send_summary(bot, message.chat.id, session)


@Client.on_callback_query(filters.regex(r"^batch:cancel$") & OWNER)
async def cb_cancel(bot: Client, call: CallbackQuery):
    session = sessions.get(call.from_user.id)
    session.batch = []
    await call.answer()
    with suppress(Exception):
        await call.message.edit_text(tiny("🚫 Batch cancelled."))


@Client.on_callback_query(filters.regex(r"^batch:settings$") & OWNER)
async def cb_settings(bot: Client, call: CallbackQuery):
    from handler.setting import open_dashboard  # lazy: avoids circular import
    await call.answer()
    with suppress(Exception):
        await call.message.delete()
    await open_dashboard(bot, call.message.chat.id, call.from_user.id, from_batch=True)


@Client.on_callback_query(filters.regex(r"^batch:start$") & OWNER)
async def cb_start(bot: Client, call: CallbackQuery):
    session = sessions.get(call.from_user.id)
    if session.lock.locked():
        return await call.answer(tiny("A task is already running."), show_alert=True)
    items = list(session.batch)
    if not items:
        return await call.answer(tiny("No batch found. Use /batch again."), show_alert=True)
    await call.answer()

    chat_id, status_id = call.message.chat.id, call.message.id
    async with session.lock:
        session.cancel.clear()
        done, failed, cancelled = [], [], False
        total_time = 0.0
        with suppress(Exception):
            await call.message.edit_text(tiny("<b>Starting…</b>"), reply_markup=cancel_kb())
        for i, media in enumerate(items, 1):
            if session.cancel.is_set():
                cancelled = True
                break
            res = await run_one(bot, session, media, chat_id=chat_id, status_id=status_id,
                                files_left=f"{i}/{len(items)}", markup=cancel_kb())
            total_time += res.seconds
            if res.ok:
                done.append(res)
            elif res.cancelled:
                cancelled = True
                break
            else:
                failed.append((media.name, res.error))

        session.batch = []
        for m in items:
            session.buffer.pop(m.message_id, None)

        lines = ["<b>{title}</b>", "", "<b>Uploaded:</b> {ok}/{n}", "<b>Failed:</b> {bad}",
                 "<b>Time:</b> {time}"]
        vals = dict(title="🚫 Batch Cancelled" if cancelled else "✅ Batch Completed",
                    ok=len(done), n=len(items), bad=len(failed), time=human_time(total_time))
        text = tl("\n".join(lines), **vals)
        for name, err in failed[:10]:
            text += "\n" + tl("❌ <code>{n}</code>: {e}", n=name[:40], e=err[:80])
        with suppress(Exception):
            await bot.edit_message_text(chat_id, status_id, text)
