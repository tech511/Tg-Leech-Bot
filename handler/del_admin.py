"""/del_admin [user id] - owner only. Shows buttons and asks before removing."""
from contextlib import suppress

from pyrogram import Client, filters
from pyrogram.types import CallbackQuery, InlineKeyboardButton, Message

import config
from handler.admin_info import list_admins, remove_admin
from helper.access import NOT_OWNER_TEXT, OWNER, OWNER_ONLY
from helper.ui import btn, kb, tiny, tl


async def _panel():
    admins = await list_admins()
    if not admins:
        return tiny("No admins added yet. Use /add_admin."), kb([btn("Close", "del:close")])
    rows = [[InlineKeyboardButton(f"🗑 {a['name']} ({a['_id']})"[:60], callback_data=f"del:ask:{a['_id']}")]
            for a in admins]
    rows.append([btn("Close", "del:close")])
    return tl("<b>👮 Admins:</b> {n}\n\nTap one to remove their access.", n=len(admins)), kb(*rows)


def _confirm(admin: dict):
    return (tl("<b>Remove access for {n} (<code>{i}</code>)?</b>\n\nTheir running tasks will be cancelled.",
               n=admin["name"], i=admin["_id"]),
            kb([btn("Remove", f"del:yes:{admin['_id']}"), btn("Back", "del:list")]))


@Client.on_message(filters.command("del_admin") & filters.private & OWNER)
async def cmd_del_admin(bot: Client, message: Message):
    if message.from_user.id != config.OWNER_ID:
        return await message.reply(tiny(NOT_OWNER_TEXT))
    arg = message.command[1] if len(message.command) > 1 else ""
    admin = next((a for a in await list_admins() if str(a["_id"]) == arg), None)
    text, markup = _confirm(admin) if admin else await _panel()
    await message.reply(text, reply_markup=markup)


@Client.on_callback_query(filters.regex(r"^del:") & OWNER_ONLY)
async def cb_del_admin(bot: Client, call: CallbackQuery):
    _, action, *arg = call.data.split(":")
    msg = call.message
    if action == "close":
        await call.answer()
        with suppress(Exception):
            await msg.delete()
        return
    admin = next((a for a in await list_admins() if arg and str(a["_id"]) == arg[0]), None)
    if action == "yes" and admin:
        await remove_admin(bot, admin["_id"])
        await call.answer(tiny("Access removed."))
    else:
        await call.answer()
    text, markup = _confirm(admin) if action == "ask" and admin else await _panel()
    with suppress(Exception):
        await msg.edit_text(text, reply_markup=markup)
