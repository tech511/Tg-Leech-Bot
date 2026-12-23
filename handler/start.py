"""/start, plus the help / about / setting / close buttons."""
import html
from contextlib import suppress

from pyrogram import Client, filters
from pyrogram.types import CallbackQuery, Message

import config
from helper.access import OWNER
from helper.session import sessions
from helper.ui import btn, kb, send_panel, tiny


def main_kb():
    row2 = [btn("Setting", "start:setting")]
    if config.UPDATE_CHANNEL_URL:
        row2.append(btn("Update Channel", url=config.UPDATE_CHANNEL_URL))
    return kb([btn("Help", "start:help"), btn("About", "start:about")], row2,
              [btn("Close", "start:close")])


def back_kb():
    return kb([btn("Back", "start:home")], [btn("Close", "start:close")])


async def _show(bot: Client, chat_id: int, name: str, page: str) -> None:
    caption, image, markup = {
        "home": (config.START_CAPTION, config.START_IMAGE, main_kb()),
        "help": (config.HELP_CAPTION, config.HELP_IMAGE, back_kb()),
        "about": (config.ABOUT_CAPTION, config.ABOUT_IMAGE, back_kb()),
    }[page]
    await send_panel(bot, chat_id, tiny(caption).replace("{name}", html.escape(name)),
                     markup, image or None)


@Client.on_message(filters.private & ~OWNER, group=-1)
async def deny(bot: Client, message: Message):
    await message.reply(tiny("🔒 This is a private bot."))
    message.stop_propagation()


# A command cancels any pending question. This runs before every other handler.
@Client.on_message(filters.private & OWNER & filters.regex(r"^/"), group=-2)
async def reset_input(bot: Client, message: Message):
    await sessions.get(message.from_user.id).fsm.clear()


@Client.on_message(filters.command("start") & filters.private & OWNER)
async def cmd_start(bot: Client, message: Message):
    await _show(bot, message.chat.id, message.from_user.first_name, "home")


@Client.on_callback_query(filters.regex(r"^start:") & OWNER)
async def on_start_cb(bot: Client, call: CallbackQuery):
    action, msg = call.data.split(":")[1], call.message
    await call.answer()
    with suppress(Exception):
        await msg.delete()  # replace the current message
    if action in ("help", "about", "home"):
        await _show(bot, msg.chat.id, call.from_user.first_name, action)
    elif action == "setting":
        from handler.setting import open_dashboard  # lazy: avoids circular import
        await open_dashboard(bot, msg.chat.id, call.from_user.id)
