"""/leech - reply to ONE file and the bot processes it immediately."""
from contextlib import suppress

from pyrogram import Client, filters
from pyrogram.types import CallbackQuery, Message

from helper.access import OWNER
from helper.media import extract_media
from helper.pipeline import finish_text, run_one
from helper.session import sessions
from helper.ui import cancel_kb, tiny


@Client.on_message(filters.command("leech") & filters.private & OWNER)
async def cmd_leech(bot: Client, message: Message):
    session = sessions.get(message.from_user.id)
    media = extract_media(message.reply_to_message) if message.reply_to_message else None
    if media is None:
        return await message.reply(tiny("Reply to a video, audio or document with /leech."))
    if session.lock.locked():
        return await message.reply(tiny("⏳ Another task is running. Wait for it or cancel it."))

    async with session.lock:
        session.cancel.clear()
        status = await message.reply(tiny("<b>Starting…</b>"), reply_markup=cancel_kb())
        res = await run_one(bot, session, media, chat_id=message.chat.id,
                            status_id=status.id, markup=cancel_kb())
        with suppress(Exception):
            await bot.edit_message_text(message.chat.id, status.id, finish_text(res))


@Client.on_callback_query(filters.regex(r"^task:cancel$") & OWNER)
async def cb_cancel(bot: Client, call: CallbackQuery):
    session = sessions.get(call.from_user.id)
    if session.lock.locked():
        session.cancel.set()
        await call.answer(tiny("Cancelling…"))
    else:
        await call.answer(tiny("Nothing is running."), show_alert=True)
