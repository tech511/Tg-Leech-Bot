"""/main_channel - channels that /post publishes to. Stored under "main_channels",
completely separate from the upload (target) channels of /target_channel."""
from contextlib import suppress

from pyrogram import Client, filters
from pyrogram.types import CallbackQuery, InlineKeyboardButton, Message

from database.setting_info import db
from handler.target_channel import MAX_CHANNELS, _resolve
from helper.access import OWNER, in_state
from helper.session import UserError, sessions
from helper.ui import btn, kb, tiny, tl

STATE = "main_add"


async def _panel(uid: int):
    channels = (await db.get(uid))["main_channels"]
    text = tl("<b>📣 Main Channels</b>\n\n<b>Saved:</b> {n}/{max}\n\n"
              "These are used only by /post. Tap 🗑 to delete a channel.",
              n=len(channels), max=MAX_CHANNELS)
    rows = [[InlineKeyboardButton(f"🗑 {c['title']}"[:60], callback_data=f"mc:del:{c['id']}")]
            for c in channels]
    rows.append([btn("Add Channel", "mc:add"), btn("Close", "mc:close")])
    return text, kb(*rows)


def _ask() -> str:
    return tiny("<b>Send a main channel</b>\n\nChannel ID, @username, t.me link, or forward a message "
                "from it. The bot must be an admin there with permission to post.")


def _done_kb():
    return kb([btn("Done", "mc:done")])


@Client.on_message(filters.command("main_channel") & filters.private & OWNER)
async def cmd_main_channel(bot: Client, message: Message):
    uid = message.from_user.id
    await sessions.get(uid).fsm.clear()
    text, markup = await _panel(uid)
    await message.reply(text, reply_markup=markup)


@Client.on_callback_query(filters.regex(r"^mc:") & OWNER)
async def on_cb(bot: Client, call: CallbackQuery):
    uid, msg = call.from_user.id, call.message
    _, action, *arg = call.data.split(":")
    fsm = sessions.get(uid).fsm
    await fsm.clear()
    if action == "add":
        await call.answer()
        await fsm.set_state(STATE)
        return await msg.edit_text(_ask(), reply_markup=_done_kb())
    if action == "del":
        channels = (await db.get(uid))["main_channels"]
        await db.update(uid, {"main_channels": [c for c in channels if str(c["id"]) != arg[0]]})
        await call.answer(tiny("Channel removed."))
    else:
        await call.answer()
    if action == "close":
        with suppress(Exception):
            await msg.delete()
        return
    text, markup = await _panel(uid)
    with suppress(Exception):
        await msg.edit_text(text, reply_markup=markup)


# group 0 + stop_propagation: must run before setting.py's catch-all in group 1.
@Client.on_message(filters.private & OWNER & in_state(STATE), group=0)
async def got_main_channel(bot: Client, message: Message):
    uid = message.from_user.id
    try:
        chat = await _resolve(bot, message)
        channels = (await db.get(uid))["main_channels"]
        if any(c["id"] == chat.id for c in channels):
            raise UserError("This channel is already saved.")
        if len(channels) >= MAX_CHANNELS:
            raise UserError("No room left. Delete a channel first.")
    except UserError as e:
        await message.reply(tiny(f"❌ {e}"), reply_markup=_done_kb())
    else:
        channels.append({"id": chat.id, "title": chat.title or str(chat.id)})
        await db.update(uid, {"main_channels": channels})
        await message.reply(tl("✅ Saved: {t}\n\nSend another one or tap Done.", t=chat.title or chat.id),
                            reply_markup=_done_kb())
    message.stop_propagation()
