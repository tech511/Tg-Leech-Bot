"""/add_admin <user id> - owner only."""
from contextlib import suppress

from pyrogram import Client, filters
from pyrogram.types import CallbackQuery, Message

import config
from handler.admin_info import add_admin, is_fixed, list_admins
from helper.access import NOT_OWNER_TEXT, OWNER, OWNER_ONLY, in_state
from helper.session import sessions
from helper.ui import btn, kb, tiny, tl

STATE = "admin_add"


async def _add(bot: Client, message: Message, value: str) -> bool:
    value = value.strip()
    if not (value.isdigit() and 5 <= len(value) <= 15):
        await message.reply(tiny("❌ Send a numeric user ID, for example 123456789."))
        return False
    uid = int(value)
    if is_fixed(uid) or any(a["_id"] == uid for a in await list_admins()):
        await message.reply(tiny("This user already has access."))
        return True
    name, note = str(uid), ""
    try:
        user = await bot.get_users(uid)
        name = user.first_name or name
    except Exception:
        pass
    await add_admin(uid, name)
    try:
        await bot.send_message(uid, tiny("✅ You can now use this bot. Send /start."))
    except Exception:
        note = tiny("\n\nAsk them to open the bot and send /start.")
    await message.reply(tl("✅ Access given to {n} (<code>{i}</code>).", n=name, i=uid) + note)
    return True


@Client.on_message(filters.command("add_admin") & filters.private & OWNER)
async def cmd_add_admin(bot: Client, message: Message):
    if message.from_user.id != config.OWNER_ID:
        return await message.reply(tiny(NOT_OWNER_TEXT))
    fsm = sessions.get(message.from_user.id).fsm
    await fsm.clear()
    if len(message.command) > 1:
        await _add(bot, message, message.command[1])
    else:
        await fsm.set_state(STATE)
        await message.reply(tiny("Send the user ID to give access to."),
                            reply_markup=kb([btn("Cancel", "adm:cancel")]))


@Client.on_message(filters.private & OWNER_ONLY & in_state(STATE), group=0)
async def got_admin_id(bot: Client, message: Message):
    if await _add(bot, message, message.text or ""):
        await sessions.get(message.from_user.id).fsm.clear()
    message.stop_propagation()


@Client.on_callback_query(filters.regex(r"^adm:cancel$") & OWNER_ONLY)
async def cb_cancel(bot: Client, call: CallbackQuery):
    await sessions.get(call.from_user.id).fsm.clear()
    await call.answer()
    with suppress(Exception):
        await call.message.delete()
