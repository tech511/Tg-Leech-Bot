"""Settings -> Extra Post: up to 5 saved posts. A task can end with a random one."""
from contextlib import suppress

from pyrogram import Client, filters
from pyrogram.types import CallbackQuery, Message

from database.setting_info import db
from helper import saved_post
from helper.access import OWNER, in_state
from helper.session import sessions
from helper.ui import btn, kb, tiny, tl

STATE = "extra_post_add"
MAX_POSTS = 7


async def _panel(uid: int):
    posts = (await db.get(uid))["extra_posts"]
    text = tl("<b>📮 Extra Posts</b>\n\n<b>Saved:</b> {n}/{max}\n\n"
              "One of these is sent at the end of a task, picked at random.",
              n=len(posts), max=MAX_POSTS)
    rows = []
    for i, post in enumerate(posts):
        text += "\n" + tl("{i}. {d}", i=i + 1, d=saved_post.describe(post))
        rows.append([btn(f"View {i + 1}", f"ep:view:{i}"), btn(f"🗑 Delete {i + 1}", f"ep:del:{i}")])
    if len(posts) < MAX_POSTS:
        rows.append([btn("Add Post", "ep:add")])
    rows.append([btn("Close", "ep:close")])
    return text, kb(*rows)


@Client.on_callback_query(filters.regex(r"^ep:(open|add|close|back|(view|del):\d)$") & OWNER)
async def cb_extra(bot: Client, call: CallbackQuery):
    uid, msg = call.from_user.id, call.message
    _, action, *arg = call.data.split(":")
    fsm = sessions.get(uid).fsm
    await fsm.clear()
    if action == "close":
        await call.answer()
        with suppress(Exception):
            await msg.delete()
        return
    if action == "open":  # a new message: the settings dashboard may be a photo
        await call.answer()
        text, markup = await _panel(uid)
        return await bot.send_message(msg.chat.id, text, reply_markup=markup)
    posts = (await db.get(uid))["extra_posts"]
    if action == "add":
        await call.answer()
        await fsm.set_state(STATE)
        return await msg.edit_text(
            tiny("<b>Send the post.</b>\n\nText, photo, video, file or sticker. Links inside the text "
                 "and URL buttons are kept. Forwarding is fine: no forward tag will be shown."),
            reply_markup=kb([btn("Back", "ep:back")]))
    if action in ("view", "del") and int(arg[0]) < len(posts):
        if action == "view":
            await call.answer()
            try:
                await saved_post.send(bot, msg.chat.id, posts[int(arg[0])])
            except Exception as e:
                await bot.send_message(msg.chat.id, tl("❌ Could not send it: {e}", e=str(e)[:150]))
            return
        posts.pop(int(arg[0]))
        await db.update(uid, {"extra_posts": posts})
        await call.answer(tiny("Deleted."))
    else:
        await call.answer()
    text, markup = await _panel(uid)
    with suppress(Exception):
        await msg.edit_text(text, reply_markup=markup)


# group 0 + stop_propagation: must run before setting.py's catch-all in group 1.
@Client.on_message(filters.private & OWNER & in_state(STATE), group=0)
async def got_extra_post(bot: Client, message: Message):
    uid = message.from_user.id
    posts = (await db.get(uid))["extra_posts"]
    try:
        if len(posts) >= MAX_POSTS:
            raise ValueError("You already have 5 posts. Delete one first.")
        posts.append(saved_post.capture(message))
    except ValueError as e:
        await message.reply(tiny(f"❌ {e}"), reply_markup=kb([btn("Back", "ep:back")]))
    else:
        await db.update(uid, {"extra_posts": posts})
        await sessions.get(uid).fsm.clear()
        text, markup = await _panel(uid)
        await message.reply(text, reply_markup=markup)
    message.stop_propagation()
