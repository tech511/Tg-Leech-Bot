"""/batch - send many files, reply to the FIRST one with /batch.
"/batch 12" takes only 12 files. Also holds the setup steps shared with
/custom_leech: choose channel -> choose thumbnail -> Start -> task queue."""
import asyncio
from contextlib import suppress

from pyrogram import Client, filters
from pyrogram.types import CallbackQuery, InlineKeyboardButton, Message

import config
from database.setting_info import db
from helper import detector
from helper import image as img
from helper.access import NO_STATE, OWNER, in_state
from helper.management import Draft, queue_of, thumb_path, with_rename
from helper.media import extract_media, split_name
from helper.progress import human_size
from helper.rename import PLACEHOLDER, TOTAL, batch_offsets, total_error, total_overflow
from helper.session import sessions
from helper.ui import btn, kb, tiny, tl

THUMB_STATE = "task_thumb"
RENAME_STATE = "task_rename"
END_STATE = "task_sticker2"


def _short(name: str) -> str:
    return name if len(name) <= 45 else name[:22] + "…" + name[-22:]


def rename_label(draft: Draft, settings: dict) -> str:
    r = with_rename(settings, draft)["rename"]
    fmt = r["format"] if r["enabled"] else ""
    if not fmt:
        return "Basic (S E quality)" if draft.kind == "custom" else "Keep original names"
    return fmt if len(fmt) <= 60 else fmt[:59] + "…"


def thumb_label(draft: Draft, settings: dict) -> str:
    if draft.thumb_mode == "none":
        return "None"
    if draft.thumb_mode == "custom":
        return "Custom (this task only)"
    has = settings["thumb"]["enabled"] and settings["thumb"]["set"]
    return "Default" if has else "Default (none set)"


async def dest_label(draft: Draft, settings: dict) -> str:
    """Also stores a readable title on the draft for the status messages."""
    if draft.dest is None:
        ch = settings["channel"]
        draft.dest_title = (ch["title"] or str(ch["id"])) if ch["enabled"] and ch["id"] else "This chat"
    return draft.dest_title


def extras_lines(draft: Draft) -> str:
    """The sticker / extra post choices, for the ready panels."""
    if not draft.sticker:
        first = "none"
    else:
        first = "after each episode" if draft.sticker_every == -1 else f"after every {draft.sticker_every} files"
    if draft.sticker2 is None:
        second = "not chosen yet"
    elif not draft.sticker2:
        second = "none"
    else:
        second = "after each season" if draft.sticker2_mode == "season" else "at the end"
    extra = {None: "not chosen yet", True: "yes (random)", False: "no"}[draft.extra]
    return tl("<b>1st Sticker:</b> {a}\n<b>2nd Sticker:</b> {b}\n<b>Extra Post:</b> {c}",
              a=first, b=second, c=extra)


async def _extras_panel(draft: Draft):
    """Next unanswered end-of-task question, or None."""
    d = f"d:{draft.id}"
    fsm = sessions.get(draft.user_id).fsm
    if draft.sticker2 is None:
        await fsm.clear()
        await fsm.set_state(END_STATE)
        await fsm.update_data(draft=draft.id)
        return (tl("<b>🎟 Send the 2nd sticker</b>\n\nIt is sent at the end of all files or after a "
                   "season. Or tap No Sticker."),
                kb([btn("No Sticker", f"{d}:x2:none"), btn("Cancel", f"{d}:cancel")]))
    if draft.sticker2 and draft.sticker2_mode is None:
        if not draft.seq:  # /batch has no seasons
            draft.sticker2_mode = "end"
        else:
            return (tl("<b>When should the 2nd sticker be sent?</b>"),
                    kb([btn("At End Of All Files", f"{d}:x2:end")],
                       [btn("After Each Season", f"{d}:x2:season")]))
    if draft.extra is None:
        if not (await db.get(draft.user_id))["extra_posts"]:
            draft.extra = False  # nothing saved: Settings -> Extra Post
        else:
            return (tl("<b>📮 Send an extra post when this task finishes?</b>"),
                    kb([btn("Yes", f"{d}:xp:yes"), btn("No", f"{d}:xp:no")]))
    return None


def _extras_missing(draft: Draft) -> bool:
    return (draft.sticker2 is None or draft.extra is None
            or bool(draft.sticker2 and draft.sticker2_mode is None))


async def summary(draft: Draft):
    s = await db.get(draft.user_id)
    items, custom = draft.items, draft.kind == "custom"
    text = tl("<b>{title}</b>\n\n<b>Total Files:</b> {n}\n<b>Total Size:</b> {size}\n"
              "<b>First:</b> <code>{first}</code>\n<b>Last:</b> <code>{last}</code>\n\n"
              "<b>Channel:</b> {ch}\n<b>Rename:</b> <code>{ren}</code>\n<b>Thumbnail:</b> {thumb}",
              title="🎬 Custom Leech Ready" if custom else "📦 Batch Ready",
              n=len(items), size=human_size(sum(m.size for m in items)),
              first=_short(items[0].name), last=_short(items[-1].name),
              ch=await dest_label(draft, s), thumb=thumb_label(draft, s), ren=rename_label(draft, s))
    if draft.sticker2 is not None:
        text += "\n" + extras_lines(draft)
    r = with_rename(s, draft)["rename"]
    used = {k.lower() for k in PLACEHOLDER.findall(r["format"])}
    if (not custom and len(items) > 1 and r["enabled"] and r["format"] and not TOTAL.search(r["format"])
            and not used & {"season episode", "episode", "name"}):
        text += "\n\n" + tl("⚠️ This format has no episode or name, so files may get the same name.")
    if not custom and r["enabled"] and TOTAL.search(r["format"]):
        offsets = batch_offsets([(split_name(m)[0], m.caption) for m in items])
        over = total_overflow(r["format"], max(offsets))
        if over:
            text += "\n\n" + tl("⚠️ {w}", w=over)
    used_now = queue_of(draft.user_id).claimed()
    if draft.reuse and any(m.message_id in used_now for m in items):
        text += "\n\n" + tl("⚠️ Some of these files are already in a task. Start will process them again.")
    if len(items) >= config.MAX_BATCH_FILES:
        text += "\n\n" + tl("⚠️ Limited to {n} files per run.", n=config.MAX_BATCH_FILES)
    d = f"d:{draft.id}"
    second = btn("Add Sequence", f"{d}:seq") if custom else btn("Setting", f"{d}:settings")
    return text, kb([btn("Start", f"{d}:start"), second], [btn("Cancel", f"{d}:cancel")])


def _channel_panel(draft: Draft, targets: list):
    rows = [[InlineKeyboardButton(f"📢 {t['title']}"[:60], callback_data=f"d:{draft.id}:ch:{t['id']}")]
            for t in targets]
    rows.append([btn("Default", f"d:{draft.id}:ch:0")])
    rows.append([btn("Cancel", f"d:{draft.id}:cancel")])
    return tl("<b>Where should these {n} files go?</b>", n=len(draft.items)), kb(*rows)


def _thumb_panel(draft: Draft):
    d = f"d:{draft.id}"
    return (tl("<b>🖼 Thumbnail for this task</b>\n\nAnother task is running. Choose for these {n} files:",
               n=len(draft.items)),
            kb([btn("Skip", f"{d}:th:none"), btn("Use Default", f"{d}:th:default")],
               [btn("Set Thumbnail", f"{d}:th:set")], [btn("Cancel", f"{d}:cancel")]))


def _rename_panel(draft: Draft):
    d = f"d:{draft.id}"
    return (tl("<b>✏️ Rename for this task</b>\n\nAnother task is running. Choose for these {n} files:",
               n=len(draft.items)),
            kb([btn("Skip", f"{d}:rn:none"), btn("Use Default", f"{d}:rn:default")],
               [btn("Set Format", f"{d}:rn:set")], [btn("Cancel", f"{d}:cancel")]))


def _needs_answers(draft: Draft) -> bool:
    return queue_of(draft.user_id).busy and None in (draft.rename_mode, draft.thumb_mode)


async def next_step(draft: Draft):
    """(text, keyboard) for whatever the draft still needs."""
    if not draft.dest_chosen:
        targets = (await db.get(draft.user_id))["targets"]
        if targets:
            return _channel_panel(draft, targets)
        draft.dest_chosen = True
    if queue_of(draft.user_id).busy:
        if draft.rename_mode is None:
            return _rename_panel(draft)
        if draft.thumb_mode is None:
            return _thumb_panel(draft)
    # /batch and a sequence are ready to ask now; plain /custom_leech is asked at Start
    if (draft.kind == "batch" or draft.seq or draft.ask_extras) and _extras_missing(draft):
        panel = await _extras_panel(draft)
        if panel:
            return panel
    if draft.seq:  # custom_leech with a sequence: show the new names again
        return await PREVIEWS[draft.kind](draft)
    return await summary(draft)


async def open_draft(message: Message, kind: str, command: str, count: int = 0) -> None:
    uid = message.from_user.id
    session, queue = sessions.get(uid), queue_of(uid)
    first = message.reply_to_message
    if first is None or extract_media(first) is None:
        await message.reply(tiny("Send your files first, then reply to the first file with ") + command + ".")
        return
    if first.id not in session.buffer:  # cleared, or the bot restarted
        session.close_set()
        session.remember(extract_media(first))
        session.close_set()
    claimed = queue.claimed()
    again = first.id in claimed  # deliberately processing files a second time
    own_set = session.set_of.get(first.id)
    items = [m for mid, m in sorted(session.buffer.items())
             if mid >= first.id and (again or mid not in claimed)
             and (count or session.set_of.get(mid) == own_set)]  # "/batch 24" may cross sets
    items = items[: min(count or config.MAX_BATCH_FILES, config.MAX_BATCH_FILES)]
    session.close_set()
    await session.fsm.clear()
    detector.cancel(uid)
    draft = queue.new_draft(kind, items)
    draft.reuse = again
    text, markup = await next_step(draft)
    await message.reply(text, reply_markup=markup)


async def start_draft(bot: Client, call: CallbackQuery, draft: Draft, make_names=None) -> None:
    queue = queue_of(draft.user_id)
    if _needs_answers(draft) or _extras_missing(draft):  # something not asked yet
        draft.ask_extras = True
        await call.answer()
        text, markup = await next_step(draft)
        await call.message.edit_text(text, reply_markup=markup)
        return
    await call.answer()
    with suppress(Exception):
        await call.message.edit_text(tiny("<b>Starting…</b>"), )
    task = await queue.start(bot, draft.id, call.message.chat.id, call.message.id, make_names)
    if task is None:
        with suppress(Exception):
            await call.message.edit_text(tiny("❌ Some of these files are already in another task."))


async def send_summary(bot: Client, chat_id: int, session) -> None:
    """Used by setting.py when Settings (opened from /batch) is closed."""
    draft = queue_of(session.user_id).drafts.get(session.batch[0])
    session.batch = []
    if draft:
        text, markup = await summary(draft)
        await bot.send_message(chat_id, text, reply_markup=markup)


# Remembers every media message the user sends, so /batch can find them later.
@Client.on_message(filters.private & OWNER & NO_STATE & (filters.video | filters.document | filters.audio | filters.animation), group=2)
async def collect(bot: Client, message: Message):
    media = extract_media(message)
    if media is None:
        return
    uid = message.from_user.id
    sessions.get(uid).remember(media)
    detector.note(bot, uid, message.chat.id, media.size)


@Client.on_message(filters.command("batch") & filters.private & OWNER)
async def cmd_batch(bot: Client, message: Message):
    arg = message.command[1] if len(message.command) > 1 else ""
    await open_draft(message, "batch", "/batch", int(arg) if arg.isdigit() else 0)


# /custom_leech "start" is handled here too; it passes its names through this hook.
NAME_MAKERS: dict = {}
PREVIEWS: dict = {}  # kind -> async (draft) -> (text, keyboard)


@Client.on_callback_query(filters.regex(r"^d:\d+:(start|cancel|settings|ch|th|rn|x2|xp)") & OWNER)
async def cb_draft(bot: Client, call: CallbackQuery):
    uid, msg = call.from_user.id, call.message
    _, draft_id, action, *arg = call.data.split(":")
    queue, session = queue_of(uid), sessions.get(uid)
    draft = queue.drafts.get(int(draft_id))
    if draft is None:
        return await call.answer(tiny("This panel expired. Send the command again."), show_alert=True)

    if action == "start":
        maker = NAME_MAKERS.get(draft.kind) if draft.seq else None
        return await start_draft(bot, call, draft, maker)
    await call.answer()
    if action == "cancel":
        queue.drop_draft(draft.id)
        await session.fsm.clear()
        return await msg.edit_text(tiny("🚫 Cancelled."))
    if action == "settings":
        from handler.setting import open_dashboard  # lazy: avoids circular import
        with suppress(Exception):
            await msg.delete()
        await open_dashboard(bot, msg.chat.id, uid, from_batch=True)
        session.batch = [draft.id]  # lets setting.py bring this panel back
        return

    if action == "ch":
        targets = (await db.get(uid))["targets"]
        chosen = next((t for t in targets if str(t["id"]) == arg[0]), None)
        if arg[0] != "0" and chosen is None:
            text, markup = _channel_panel(draft, targets)  # it was deleted meanwhile
            return await msg.edit_text(text, reply_markup=markup)
        draft.dest = chosen["id"] if chosen else None
        draft.dest_title = chosen["title"] if chosen else ""
        draft.dest_chosen = True
    elif action == "x2":
        await session.fsm.clear()
        if arg[0] == "none":
            draft.sticker2 = ""
        elif draft.sticker2:
            draft.sticker2_mode = arg[0]
    elif action == "xp":
        await session.fsm.clear()
        draft.extra = arg[0] == "yes"
    elif action == "rn":
        await session.fsm.clear()
        if arg[0] == "set":
            await session.fsm.set_state(RENAME_STATE)
            await session.fsm.update_data(draft=draft.id)
            return await msg.edit_text(
                tl("<b>Send the rename format for this task.</b>\n\nExample:\n<code>{ex}</code>\n\n"
                   "You can use: <code>{keys}</code>", ex="Show Name {Season Episode} {quality}",
                   keys="{Season Episode} {season} {episode} {quality} {name}"),
                reply_markup=kb([btn("Skip", f"d:{draft.id}:rn:none"),
                                 btn("Use Default", f"d:{draft.id}:rn:default")]))
        draft.rename_mode = arg[0]
    elif arg[0] == "set":
        await session.fsm.clear()
        await session.fsm.set_state(THUMB_STATE)
        await session.fsm.update_data(draft=draft.id)
        return await msg.edit_text(
            tiny("Send the thumbnail image for this task."),
            reply_markup=kb([btn("Skip", f"d:{draft.id}:th:none"),
                             btn("Use Default", f"d:{draft.id}:th:default")]))
    else:
        await session.fsm.clear()
        draft.thumb_mode = arg[0]
    text, markup = await next_step(draft)
    await msg.edit_text(text, reply_markup=markup)


# group 0 + stop_propagation: handled before setting.py's catch-all.
@Client.on_message(filters.private & OWNER & in_state(THUMB_STATE) & (filters.photo | filters.document), group=0)
async def got_task_thumb(bot: Client, message: Message):
    uid = message.from_user.id
    fsm = sessions.get(uid).fsm
    draft = queue_of(uid).drafts.get((await fsm.get_data()).get("draft"))
    doc = message.document
    obj = message.photo or (doc if doc and (doc.mime_type or "").startswith("image/") else None)
    if draft is None:
        await fsm.clear()
        await message.reply(tiny("This request expired. Send the command again."))
    elif obj is None or (obj.file_size or 0) > 10 * config.MB:
        await message.reply(tiny("❌ Please send a valid image (max 10 MB)."))
    else:
        try:
            raw = await bot.download_media(message, in_memory=True)
            data = await asyncio.to_thread(img.make_thumbnail, bytes(raw.getbuffer()))
        except Exception:
            await message.reply(tiny("❌ I could not read that image. Try another one."))
        else:
            thumb_path(uid, draft.id).write_bytes(data)
            draft.thumb_mode = "custom"
            await fsm.clear()
            text, markup = await next_step(draft)
            await message.reply(text, reply_markup=markup)
    message.stop_propagation()


@Client.on_message(filters.private & OWNER & in_state(RENAME_STATE) & filters.text, group=0)
async def got_task_rename(bot: Client, message: Message):
    uid = message.from_user.id
    fsm = sessions.get(uid).fsm
    draft = queue_of(uid).drafts.get((await fsm.get_data()).get("draft"))
    value = " ".join(message.text.split())
    if draft is None:
        await fsm.clear()
        await message.reply(tiny("This request expired. Send the command again."))
    elif not value or len(value) > 200:
        await message.reply(tiny("❌ Send a format of 1-200 characters."))
    elif total_error(value):
        await message.reply(tl("❌ {e}", e=total_error(value)))
    else:
        draft.rename_mode, draft.rename_format = "custom", value
        await fsm.clear()
        text, markup = await next_step(draft)
        await message.reply(text, reply_markup=markup)
    message.stop_propagation()


@Client.on_message(filters.private & OWNER & in_state(END_STATE), group=0)
async def got_end_sticker(bot: Client, message: Message):
    uid = message.from_user.id
    fsm = sessions.get(uid).fsm
    draft = queue_of(uid).drafts.get((await fsm.get_data()).get("draft"))
    if draft is None:
        await fsm.clear()
        await message.reply(tiny("This request expired. Send the command again."))
    elif not message.sticker:
        await message.reply(tiny("Send a sticker, or tap No Sticker."),
                            reply_markup=kb([btn("No Sticker", f"d:{draft.id}:x2:none")]))
    else:
        draft.sticker2, draft.sticker2_mode = message.sticker.file_id, None
        await fsm.clear()
        text, markup = await next_step(draft)
        await message.reply(text, reply_markup=markup)
    message.stop_propagation()


@Client.on_callback_query(filters.regex(r"^q:cancel:\d+$") & OWNER)
async def cb_cancel_task(bot: Client, call: CallbackQuery):
    found = await queue_of(call.from_user.id).cancel(bot, int(call.data.split(":")[2]))
    await call.answer(tiny("Cancelling…" if found else "That task has already ended."))
