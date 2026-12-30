"""/autodelete [on|off] - remove your source files from this chat after a task finishes."""
from pyrogram import Client, filters
from pyrogram.types import Message

from database.setting_info import db
from helper.access import OWNER
from helper.ui import tiny


@Client.on_message(filters.command("autodelete") & filters.private & OWNER)
async def cmd_autodelete(bot: Client, message: Message):
    uid = message.from_user.id
    arg = message.command[1].lower() if len(message.command) > 1 else ""
    enabled = {"on": True, "off": False}.get(arg, not (await db.get(uid))["autodelete"])
    await db.update(uid, {"autodelete": enabled})
    await message.reply(tiny(
        "🗑 Auto delete is ON. Uploaded source files are removed from this chat when a task finishes."
        if enabled else
        "📌 Auto delete is OFF. Your files stay in this chat.") + tiny("\n\nApplies to new tasks."))
