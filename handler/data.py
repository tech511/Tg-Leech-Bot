"""/data - how much data the bot has used."""
from contextlib import suppress

from pyrogram import Client, filters
from pyrogram.errors import MessageNotModified
from pyrogram.types import CallbackQuery, Message

import config
from database.setting_info import db
from helper import usage
from helper.access import OWNER
from helper.progress import human_size
from helper.ui import btn, kb, tiny, tl

ICONS = {"Today": "📅", "Yesterday": "🕘", "Last 7 Days": "🗓", "This Month": "📆",
         "Last Month": "⏮", "Total": "💾"}


async def render(uid: int):
    await usage.flush()  # include files that are transferring right now
    now = usage.today()
    text = tl("<b>📊 Data Usage</b>")
    for label, down, up in usage.summarize(await db.list_usage(uid), now):
        text += "\n<blockquote>" + tl("{icon} <b>{p}</b>: {all}\n⬇️ {d} ┊ ⬆️ {u}", icon=ICONS[label],
                                     p=tiny(label), all=human_size(down + up),
                                     d=human_size(down), u=human_size(up)) + "</blockquote>"
    if uid == config.OWNER_ID:
        everyone = await db.list_usage(None)
        if any(r["user"] != uid for r in everyone):
            rows = {label: down + up for label, down, up in usage.summarize(everyone, now)}
            text += "\n" + tl("👥 <b>All users</b> - this month: {m}, total: {t}",
                              m=human_size(rows["This Month"]), t=human_size(rows["Total"]))
    return text, kb([btn("Refresh", "data:refresh"), btn("Close", "data:close")])


@Client.on_message(filters.command("data") & filters.private & OWNER)
async def cmd_data(bot: Client, message: Message):
    text, markup = await render(message.from_user.id)
    await message.reply(text, reply_markup=markup)


@Client.on_callback_query(filters.regex(r"^data:(refresh|close)$") & OWNER)
async def cb_data(bot: Client, call: CallbackQuery):
    if call.data == "data:close":
        await call.answer()
        with suppress(Exception):
            await call.message.delete()
        return
    text, markup = await render(call.from_user.id)
    try:
        await call.message.edit_text(text, reply_markup=markup)
    except MessageNotModified:
        return await call.answer(tiny("Already up to date."))
    await call.answer(tiny("Updated."))
