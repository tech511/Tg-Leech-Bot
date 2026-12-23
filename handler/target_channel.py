"""/target_channel - save several upload channels in the database, or delete them."""
import re
from contextlib import suppress

from pyrogram import Client, filters
from pyrogram.enums import ChatMemberStatus, ChatType
from pyrogram.types import CallbackQuery, InlineKeyboardButton, Message

from database.setting_info import db
from helper.access import NO_STATE, OWNER, in_state, may_use_channel
from helper.session import UserError, sessions
from helper.ui import btn, kb, tiny, tl

STATE = "target_add"
MAX_CHANNELS = 30
COUNTS = (5, 8, 10, 12, 15)
_AWAIT_COUNT: set[int] = set()  # users with an open panel who may type a number


async def _panel(uid: int):
    targets = (await db.get(uid))["targets"]
    text = tl("<b>📢 Target Channels</b>\n\n<b>Saved:</b> {n}/{max}\n\n"
              "How many channels do you want to add? Tap a button or send a number.\n"
              "Tap 🗑 to delete a channel.", n=len(targets), max=MAX_CHANNELS)
    rows = [[InlineKeyboardButton(f"🗑 {t['title']}"[:60], callback_data=f"tc:del:{t['id']}")]
            for t in targets]
    rows.append([btn(str(n), f"tc:add:{n}") for n in COUNTS])
    rows.append([btn("Close", "tc:close")])
    return text, kb(*rows)


def _ask(done: int, total: int) -> str:
    return tl("<b>Send channel {i} of {n}</b>\n\nChannel ID, @username, t.me link, or forward a "
              "message from it.\nThe bot must be an admin there with permission to post.",
              i=done + 1, n=total)


def _stop_kb():
    return kb([btn("Stop", "tc:stop")])


async def _start_adding(uid: int, total: int) -> str:
    """Returns the first prompt, or raises UserError."""
    free = MAX_CHANNELS - len((await db.get(uid))["targets"])
    total = min(total, free)
    if total < 1:
        raise UserError("No room left. Delete a channel first.")
    _AWAIT_COUNT.discard(uid)
    fsm = sessions.get(uid).fsm
    await fsm.clear()
    await fsm.set_state(STATE)
    await fsm.update_data(done=0, total=total)
    return _ask(0, total)


async def _resolve(bot: Client, message: Message):
    """Turn any accepted input into a chat where the bot may post."""
    origin = getattr(message, "forward_origin", None)
    fwd = getattr(origin, "chat", None) or getattr(message, "forward_from_chat", None)
    target = fwd.id if fwd else (message.text or "").strip()
    if isinstance(target, str):
        if m := re.fullmatch(r"(?:https?://)?t\.me/c/(\d+)(?:/\d+)*/?", target):
            target = int(f"-100{m[1]}")
        elif m := re.fullmatch(r"(?:https?://)?t\.me/([A-Za-z]\w{3,31})(?:/\d+)?/?", target):
            target = m[1]
        elif re.fullmatch(r"-100\d+", target):
            target = int(target)
        elif not re.fullmatch(r"@?[A-Za-z]\w{3,31}", target):
            raise UserError("Send a channel ID (-100…), @username, link or forwarded message.")
    try:
        chat = await bot.get_chat(target)
        me = await bot.get_chat_member(chat.id, "me")
    except Exception:
        raise UserError("I can't access that chat. Add me as an admin first.")
    if chat.type not in (ChatType.CHANNEL, ChatType.SUPERGROUP):
        raise UserError("That is not a channel or group.")
    if me.status not in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER):
        raise UserError("I need to be an admin there.")
    rights = getattr(me, "privileges", None)
    if chat.type == ChatType.CHANNEL and rights and not rights.can_post_messages:
        raise UserError("Give me permission to post messages there.")
    if not await may_use_channel(bot, chat.id, message.from_user.id):
        raise UserError("You must be an admin of that channel too.")
    return chat


@Client.on_message(filters.command("target_channel") & filters.private & OWNER)
async def cmd_target(bot: Client, message: Message):
    uid = message.from_user.id
    await sessions.get(uid).fsm.clear()
    _AWAIT_COUNT.add(uid)
    text, markup = await _panel(uid)
    await message.reply(text, reply_markup=markup)


@Client.on_callback_query(filters.regex(r"^tc:") & OWNER)
async def on_cb(bot: Client, call: CallbackQuery):
    uid, msg = call.from_user.id, call.message
    _, action, *arg = call.data.split(":")
    fsm = sessions.get(uid).fsm
    if action == "add":
        try:
            prompt = await _start_adding(uid, int(arg[0]))
        except UserError as e:
            return await call.answer(str(e), show_alert=True)
        await call.answer()
        return await msg.edit_text(prompt, reply_markup=_stop_kb())

    if action == "del":
        targets = (await db.get(uid))["targets"]
        await db.update(uid, {"targets": [t for t in targets if str(t["id"]) != arg[0]]})
        await call.answer(tiny("Channel removed."))
    else:
        await call.answer()

    await fsm.clear()
    if action == "close":
        _AWAIT_COUNT.discard(uid)
        with suppress(Exception):
            await msg.delete()
        return
    _AWAIT_COUNT.add(uid)
    text, markup = await _panel(uid)
    with suppress(Exception):
        await msg.edit_text(text, reply_markup=markup)


async def _awaiting(_, __, m) -> bool:
    return bool(m.from_user) and m.from_user.id in _AWAIT_COUNT


@Client.on_message(filters.private & OWNER & NO_STATE & filters.create(_awaiting)
                   & filters.regex(r"^\s*\d{1,2}\s*$"), group=0)
async def got_count(bot: Client, message: Message):
    try:
        prompt = await _start_adding(message.from_user.id, int(message.text))
    except UserError as e:
        await message.reply(tiny(str(e)))
    else:
        await message.reply(prompt, reply_markup=_stop_kb())
    message.stop_propagation()


# group 0 + stop_propagation: must run before setting.py's catch-all in group 1.
@Client.on_message(filters.private & OWNER & in_state(STATE), group=0)
async def got_channel(bot: Client, message: Message):
    uid = message.from_user.id
    fsm = sessions.get(uid).fsm
    data = await fsm.get_data()
    try:
        chat = await _resolve(bot, message)
        targets = (await db.get(uid))["targets"]
        if any(t["id"] == chat.id for t in targets):
            raise UserError("This channel is already saved. Send a different one.")
    except UserError as e:
        await message.reply(tiny(f"❌ {e}"), reply_markup=_stop_kb())
    else:
        targets.append({"id": chat.id, "title": chat.title or str(chat.id)})
        await db.update(uid, {"targets": targets})  # saved one by one
        done = data["done"] + 1
        await message.reply(tl("✅ Saved: {t}", t=chat.title or chat.id))
        if done < data["total"]:
            await fsm.update_data(done=done)
            await message.reply(_ask(done, data["total"]), reply_markup=_stop_kb())
        else:
            await fsm.clear()
            _AWAIT_COUNT.add(uid)
            text, markup = await _panel(uid)
            await message.reply(text, reply_markup=markup)
    message.stop_propagation()
