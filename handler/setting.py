"""/settings dashboard: thumbnail, prefix, rename, metadata, watermark, channel, reset.
Every feature has its own menu and its own on/off toggle. Values are saved in MongoDB."""
import asyncio
import html
import io
from contextlib import suppress

from pyrogram import Client, filters
from pyrogram.errors import RPCError
from pyrogram.types import CallbackQuery, Message

from helper.access import OWNER, any_state, in_state, may_use_channel

import config
from database.setting_info import META_FIELDS, db
from helper import image as img
from helper import rename as rn
from helper.session import sessions
from helper.ui import btn, edit_panel, kb, send_panel, tiny
from helper.watermark import COLORS, LOGO_SIZES, OPACITIES, POSITIONS, SIZES


SHAPES = ["off", "circle", "border"]
SHAPE_LABEL = {"off": "Off", "circle": "On", "border": "On + Border"}
ARROW = dict(POSITIONS)
META_LABEL = {k: k.replace("_", " ").title() for k in META_FIELDS}
SECTION_KEY = {"thumb": "thumb", "prefix": "prefix", "rename": "rename",
               "meta": "metadata", "wm": "watermark", "channel": "channel"}
PICK = {  # action -> (setting key, cast, valid values)
    "dir": ("position", str, {c for c, _ in POSITIONS}),
    "size": ("size", int, {v for _, v in SIZES}),
    "color": ("color", str, set(COLORS)),
    "opacity": ("opacity", int, set(OPACITIES)),
}


class S:
    thumb, logo, prefix, rename = "thumb", "logo", "prefix", "rename"
    wm_text, meta, channel = "wm_text", "meta", "channel"


def _buf(data: bytes) -> io.BytesIO:
    b = io.BytesIO(data)
    b.name = "thumb.jpg"
    return b


# ── small helpers ───────────────────────────────────────────────────────
def _st(enabled: bool, configured: bool = True) -> str:
    if not configured:
        return tiny("⚪ Not set")
    return tiny("🟢 On") if enabled else tiny("🔴 Off")


def _val(v, n: int = 40) -> str:
    v = str(v or "")
    if not v:
        return tiny("not set")
    return f"<code>{html.escape(v if len(v) <= n else v[:n - 1] + '…')}</code>"


def _configured(s: dict, sec: str) -> bool:
    m, w = s["metadata"], s["watermark"]
    return {
        "thumb": s["thumb"]["set"],
        "prefix": bool(s["prefix"]["text"]),
        "rename": bool(s["rename"]["format"]),
        "meta": any(m[k] for k in META_FIELDS) or m["clear_old"],
        "wm": bool(w["text"]) or w["logo"],
        "channel": bool(s["channel"]["id"]),
    }[sec]


def _toggle_btn(on: bool, sec: str):
    return btn(f"Status: {'ON' if on else 'OFF'}", f"set:{sec}:toggle")


def _head(title: str, s: dict, sec: str) -> str:
    key = SECTION_KEY[sec]
    return (f"{tiny(f'<b>{title}</b>')}\n\n<b>{tiny('Status')}:</b> "
            f"{_st(s[key]['enabled'], _configured(s, sec))}")


# ── views: each returns (text, keyboard) ────────────────────────────────
async def v_home(uid: int):
    s = await db.get(uid)
    t, p, r, m, w, c = (s[k] for k in
                        ("thumb", "prefix", "rename", "metadata", "watermark", "channel"))
    rows = [
        ("🖼", "Thumbnail", _st(t["enabled"], t["set"]), ""),
        ("🏷", "Prefix", _st(p["enabled"], bool(p["text"])), _val(p["text"], 20) if p["text"] else ""),
        ("✏️", "Rename", _st(r["enabled"], bool(r["format"])), ""),
        ("🧬", "Metadata", _st(m["enabled"], _configured(s, "meta")), ""),
        ("💧", "Watermark", _st(w["enabled"], _configured(s, "wm")), ""),
        ("📢", "Channel", _st(c["enabled"], bool(c["id"])), _val(c["title"], 20) if c["id"] else ""),
    ]
    text = (tiny("<b>⚙️ Settings Dashboard</b>") + "\n\n"
            + "\n".join(f"{i} <b>{tiny(l)}:</b> {st} {d}".rstrip() for i, l, st, d in rows)
            + "\n\n" + tiny("Tap a button to configure it."))
    markup = kb(
        [btn("Thumbnail", "set:thumb"), btn("Set Prefix", "set:prefix")],
        [btn("Set Rename", "set:rename"), btn("Set Metadata", "set:meta")],
        [btn("Set Watermark", "set:wm"), btn("Set Channel", "set:channel")],
        [btn("Reset Settings", "set:reset")],
        [btn("Close", "set:close")],
    )
    return text, markup


async def v_thumb(uid: int):
    s = await db.get(uid)
    text = _head("🖼 Thumbnail", s, "thumb")
    return text, kb(
        [btn("Set Thumb", "set:thumb:set"), btn("Del Thumb", "set:thumb:del")],
        [btn("Show Thumb", "set:thumb:show")],
        [_toggle_btn(s["thumb"]["enabled"], "thumb")],
        [btn("Back", "set:home")],
    )


async def v_prefix(uid: int):
    s = await db.get(uid)
    text = _head("🏷 Prefix", s, "prefix") + f"\n<b>{tiny('Prefix')}:</b> {_val(s['prefix']['text'])}"
    return text, kb(
        [btn("Set Prefix", "set:prefix:set"), btn("Del Prefix", "set:prefix:del")],
        [_toggle_btn(s["prefix"]["enabled"], "prefix")],
        [btn("Back", "set:home")],
    )


async def v_rename(uid: int):
    s = await db.get(uid)
    text = (_head("✏️ Rename", s, "rename")
            + f"\n<b>{tiny('Format')}:</b> {_val(s['rename']['format'], 60)}\n\n"
            + tiny("Placeholders: ")
            + "<code>&#123;Season Episode&#125;</code> <code>&#123;quality&#125;</code> "
              "<code>&#123;name&#125;</code>")
    return text, kb(
        [btn("Set Rename", "set:rename:set"), btn("Del Rename", "set:rename:del")],
        [_toggle_btn(s["rename"]["enabled"], "rename")],
        [btn("Back", "set:home")],
    )


async def v_meta(uid: int):
    s = await db.get(uid)
    m = s["metadata"]
    lines = "\n".join(f"<b>{tiny(META_LABEL[k])}:</b> {_val(m[k], 20)}" for k in META_FIELDS)
    text = (_head("🧬 Metadata", s, "meta") + "\n" + lines
            + f"\n<b>{tiny('Clear old metadata')}:</b> {tiny('Yes' if m['clear_old'] else 'No')}")
    return text, kb(
        [btn("Set All", "set:meta:all")],
        *[[btn(META_LABEL[k], f"set:meta:f:{k}") for k in META_FIELDS[i:i + 2]]
          for i in range(0, len(META_FIELDS), 2)],
        [btn(f"Clear Old: {'ON' if m['clear_old'] else 'OFF'}", "set:meta:wipe"),
         btn("Reset Fields", "set:meta:reset")],
        [_toggle_btn(m["enabled"], "meta")],
        [btn("Back", "set:home")],
    )


async def v_wm(uid: int):
    s = await db.get(uid)
    w = s["watermark"]
    text = "\n".join([
        _head("💧 Watermark", s, "wm"),
        f"<b>{tiny('Text')}:</b> {_val(w['text'], 30)}",
        f"<b>{tiny('Font')}:</b> {_val(w['font']) if w['font'] else tiny('default')}",
        f"<b>{tiny('Logo')}:</b> {tiny('Yes' if w['logo'] else 'No')}"
        f"  <b>{tiny('Shape')}:</b> {tiny(SHAPE_LABEL[w['logo_shape']])}",
        f"<b>{tiny('Direction')}:</b> {ARROW[w['position']]}  "
        f"<b>{tiny('Size')}:</b> {w['size']}%  <b>{tiny('Logo size')}:</b> {w['logo_size']}%",
        f"<b>{tiny('Color')}:</b> {tiny(w['color'].title())}  "
        f"<b>{tiny('Opacity')}:</b> {w['opacity']}%",
    ])
    return text, kb(
        [btn("Set Text", "set:wm:text"), btn("Set Logo", "set:wm:logo")],
        [btn("Direction", "set:wm:dir"), btn(f"Circle Logo: {SHAPE_LABEL[w['logo_shape']]}", "set:wm:circle")],
        [btn("Text Size", "set:wm:size"), btn(f"Logo Size: {w['logo_size']}%", "set:wm:lsize")],
        [btn("Color", "set:wm:color"), btn("Opacity", "set:wm:opacity")],
        [btn("Clear", "set:wm:clr"), _toggle_btn(w["enabled"], "wm")],
        [btn("Back", "set:home")],
    )


async def v_font(uid: int):
    fonts = list(config.available_fonts())
    if fonts:
        text = tiny("<b>🔤 Choose a font</b>\n\nThen you will be asked for the watermark text.")
    else:
        text = tiny("<b>🔤 No fonts found</b>\n\nPut .ttf files in assets/fonts. Tap Skip to continue.")
    rows = [[btn(n, f"set:wm:font:{i}") for i, n in list(enumerate(fonts))[j:j + 2]]
            for j in range(0, len(fonts), 2)]
    rows.append([btn("Skip", "set:wm:fontskip"), btn("Back", "set:wm")])
    return text, kb(*rows)


async def v_dir(uid: int):
    cur = (await db.get(uid))["watermark"]["position"]
    grid = [[btn(("✅" if c == cur else "") + a, f"set:wm:dir:{c}") for c, a in POSITIONS[i:i + 3]]
            for i in range(0, 9, 3)]
    return tiny("<b>🧭 Watermark direction</b>"), kb(*grid, [btn("Back", "set:wm")])


async def _picker(uid: int, title: str, key: str, items: list[tuple[str, object]], act: str):
    cur = (await db.get(uid))["watermark"][key]
    row = [btn(("✅ " if v == cur else "") + label, f"set:wm:{act}:{v}") for label, v in items]
    rows = [row[i:i + 3] for i in range(0, len(row), 3)]
    return tiny(f"<b>{title}</b>"), kb(*rows, [btn("Back", "set:wm")])


async def v_size(uid):
    return await _picker(uid, "🔠 Text size", "size", [(n, v) for n, v in SIZES], "size")


async def v_color(uid):
    return await _picker(uid, "🎨 Text color", "color", [(c.title(), c) for c in COLORS], "color")


async def v_opacity(uid):
    return await _picker(uid, "🌫 Opacity", "opacity", [(f"{o}%", o) for o in OPACITIES], "opacity")


async def v_channel(uid: int):
    s = await db.get(uid)
    c = s["channel"]
    text = (_head("📢 Target Channel", s, "channel")
            + f"\n<b>{tiny('Channel')}:</b> {_val(c['title']) if c['id'] else tiny('not set')}\n\n"
            + tiny("Files are uploaded there instead of this chat, with a live progress bar."))
    return text, kb(
        [btn("Set Channel", "set:channel:set"), btn("Del Channel", "set:channel:del")],
        [_toggle_btn(c["enabled"], "channel")],
        [btn("Back", "set:home")],
    )


async def v_reset(uid: int):
    return (tiny("<b>⚠️ Reset all settings?</b>\n\nThis removes every setting, thumbnail and logo."),
            kb([btn("Yes, Reset", "set:reset:yes"), btn("Cancel", "set:home")]))


VIEWS = {
    "home": v_home, "thumb": v_thumb, "prefix": v_prefix, "rename": v_rename, "meta": v_meta,
    "wm": v_wm, "channel": v_channel, "reset": v_reset, "wm_font": v_font, "wm_dir": v_dir,
    "wm_size": v_size, "wm_color": v_color, "wm_opacity": v_opacity,
}


async def open_dashboard(bot: Client, chat_id: int, uid: int, from_batch: bool = False):
    sessions.get(uid).return_to_batch = from_batch
    text, markup = await v_home(uid)
    return await send_panel(bot, chat_id, text, markup, config.SETTING_IMAGE or None)


@Client.on_message(filters.command(["settings", "setting"]) & filters.private & OWNER)
async def cmd_settings(bot: Client, message: Message):
    await sessions.get(message.from_user.id).fsm.clear()
    await open_dashboard(bot, message.chat.id, message.from_user.id)


# ── callbacks ───────────────────────────────────────────────────────────
@Client.on_callback_query(filters.regex(r"^set:") & OWNER)
async def on_cb(bot: Client, call: CallbackQuery):
    uid, msg = call.from_user.id, call.message
    state = sessions.get(uid).fsm
    _, sec, *rest = call.data.split(":")
    act = rest[0] if rest else None
    arg = rest[1] if len(rest) > 1 else None
    photo = bool(msg.photo)
    saved = await state.get_data()
    await state.clear()

    async def show(view: str) -> None:
        text, markup = await VIEWS[view](uid)
        await edit_panel(bot, msg.chat.id, msg.id, text, markup, photo)

    async def ask(st, prompt: str, back: str, **extra) -> None:
        await state.set_state(st)
        await state.update_data(panel=msg.id, photo=photo, back=back, **extra)
        await edit_panel(bot, msg.chat.id, msg.id, tiny(prompt),
                         kb([btn("Cancel", "set:cancel")]), photo)

    async def handle() -> str | None:
        """Returns an alert text to show, or None."""
        if sec == "delmsg":
            with suppress(Exception):
                await msg.delete()
            return None
        if sec == "close":
            sess = sessions.get(uid)
            with suppress(Exception):
                await msg.delete()
            if sess.return_to_batch:
                sess.return_to_batch = False
                if sess.batch:
                    from handler.batch import send_summary  # lazy: avoids circular import
                    await send_summary(bot, msg.chat.id, sess)
            return None
        if sec == "cancel":
            await show(saved.get("back", "home"))
            return None
        if sec == "home":
            await show("home")
            return None
        if sec == "reset":
            if act == "yes":
                await db.reset(uid)
                await show("home")
            else:
                await show("reset")
            return None
        if sec not in SECTION_KEY:
            return None

        s = await db.get(uid)
        key = SECTION_KEY[sec]
        if act is None:
            await show(sec)
            return None

        if act == "toggle":
            if not _configured(s, sec):
                return "Set it up first, then turn it on."
            await db.update(uid, {f"{key}.enabled": not s[key]["enabled"]})
            await show(sec)
            return None

        if sec == "thumb":
            if act == "set":
                await ask(S.thumb, "🖼 Send an image to use as the thumbnail.\n\nTip: send it as a File (not a compressed photo) for the best quality.", "thumb")
            elif act == "del":
                if not s["thumb"]["set"]:
                    return "No thumbnail is set."
                await db.del_asset(uid, "thumb")
                await db.update(uid, {"thumb.set": False, "thumb.enabled": False})
                await show("thumb")
            elif act == "show":
                data = await db.get_asset(uid, "thumb")
                if not s["thumb"]["set"] or not data:
                    return "No thumbnail is set."
                await bot.send_photo(msg.chat.id, _buf(data),
                                     caption=tiny("Your current thumbnail"),
                                     reply_markup=kb([btn("Close", "set:delmsg")]))

        elif sec == "prefix":
            if act == "set":
                await ask(S.prefix, "🏷 Send the prefix to add to file names (max 64 characters).", "prefix")
            elif act == "del":
                await db.update(uid, {"prefix.text": "", "prefix.enabled": False})
                await show("prefix")

        elif sec == "rename":
            if act == "set":
                await ask(S.rename,
                          "✏️ Send the rename format.\n\nExample:\n"
                          "<code>Death Note In Hindi dub &#123;Season Episode&#125; &#123;quality&#125;</code>"
                          "\n\nSeason, episode and quality are detected from the old file name.",
                          "rename")
            elif act == "del":
                await db.update(uid, {"rename.format": "", "rename.enabled": False})
                await show("rename")

        elif sec == "meta":
            if act == "f" and arg in META_FIELDS:
                await ask(S.meta, f"🧬 Send the new <b>{META_LABEL[arg]}</b> name.\n"
                                  "Send <code>-</code> to clear it.", "meta", field=arg)
            elif act == "all":
                await ask(S.meta, "🧬 Send one name to fill <b>every</b> metadata field.\n"
                                  "Send <code>-</code> to clear them all.", "meta", field="all")
            elif act == "wipe":
                await db.update(uid, {"metadata.clear_old": not s["metadata"]["clear_old"]})
                await show("meta")
            elif act == "reset":
                await db.update(uid, {f"metadata.{k}": "" for k in META_FIELDS}
                                | {"metadata.clear_old": False, "metadata.enabled": False})
                await show("meta")

        elif sec == "wm":
            w = s["watermark"]
            if act == "text":
                await show("wm_font")
            elif act == "font":
                fonts = list(config.available_fonts())
                try:
                    await db.update(uid, {"watermark.font": fonts[int(arg)]})
                except (ValueError, IndexError, TypeError):
                    return "Unknown font."
                await ask(S.wm_text, "💧 Send the watermark text (max 60 characters).", "wm")
            elif act == "fontskip":
                await ask(S.wm_text, "💧 Send the watermark text (max 60 characters).", "wm")
            elif act == "logo":
                await ask(S.logo, "🖼 Send an image for the logo. Only its centre is used "
                                  "when Circle Logo is on.", "wm")
            elif act in PICK:
                key2, cast, valid = PICK[act]
                if arg is None:
                    await show(f"wm_{act}")
                else:
                    try:
                        val = cast(arg)
                    except ValueError:
                        return None
                    if val in valid:
                        await db.update(uid, {f"watermark.{key2}": val})
                    await show("wm")
            elif act == "circle":
                nxt = SHAPES[(SHAPES.index(w["logo_shape"]) + 1) % len(SHAPES)]
                await db.update(uid, {"watermark.logo_shape": nxt})
                await show("wm")
            elif act == "lsize":
                nxt = LOGO_SIZES[(LOGO_SIZES.index(w["logo_size"]) + 1) % len(LOGO_SIZES)] \
                    if w["logo_size"] in LOGO_SIZES else LOGO_SIZES[0]
                await db.update(uid, {"watermark.logo_size": nxt})
                await show("wm")
            elif act == "clr":
                await db.del_asset(uid, "logo")
                await db.update(uid, {"watermark.text": "", "watermark.logo": False,
                                      "watermark.enabled": False})
                await show("wm")

        elif sec == "channel":
            if act == "set":
                await ask(S.channel, "📢 Forward any message from the channel, or send its ID "
                                     "(like <code>-100123…</code>) or @username.\n\n"
                                     "The bot must be an admin there.", "channel")
            elif act == "del":
                await db.update(uid, {"channel.id": None, "channel.title": "", "channel.enabled": False})
                await show("channel")
        return None

    err = await handle()
    with suppress(RPCError):
        if err:
            await call.answer(tiny(err), show_alert=True)
        else:
            await call.answer()


# ── input handlers (FSM) ────────────────────────────────────────────────
async def _done(message: Message, state, bot: Client, view: str) -> None:
    data = await state.get_data()
    await state.clear()
    with suppress(Exception):
        await message.delete()
    text, markup = await VIEWS[view](message.from_user.id)
    if "panel" in data:
        await edit_panel(bot, message.chat.id, data["panel"], text, markup, data["photo"])
    else:
        await send_panel(bot, message.chat.id, text, markup, config.SETTING_IMAGE or None)


async def _image_bytes(message: Message, bot: Client) -> bytes | None:
    doc = message.document if (message.document and (message.document.mime_type or "").startswith("image/")) else None
    obj = message.photo or doc
    if obj is None or (obj.file_size or 0) > 10 * config.MB:
        return None
    buf = await bot.download_media(message, in_memory=True)
    return bytes(buf.getbuffer()) if buf else None


@Client.on_message(filters.private & OWNER & in_state(S.thumb) & (filters.photo | filters.document), group=1)
async def got_thumb(bot: Client, message: Message):
    state = sessions.get(message.from_user.id).fsm
    raw = await _image_bytes(message, bot)
    if raw is None:
        return await message.reply(tiny("❌ Please send a valid image (max 10 MB)."))
    try:
        data = await asyncio.to_thread(img.make_thumbnail, raw)
    except Exception:
        return await message.reply(tiny("❌ I could not read that image. Try another one."))
    uid = message.from_user.id
    await db.set_asset(uid, "thumb", data)
    await db.update(uid, {"thumb.set": True, "thumb.enabled": True})
    await _done(message, state, bot, "thumb")


@Client.on_message(filters.private & OWNER & in_state(S.logo) & (filters.photo | filters.document), group=1)
async def got_logo(bot: Client, message: Message):
    state = sessions.get(message.from_user.id).fsm
    raw = await _image_bytes(message, bot)
    if raw is None:
        return await message.reply(tiny("❌ Please send a valid image (max 10 MB)."))
    try:
        data = await asyncio.to_thread(img.make_logo_source, raw)
    except Exception:
        return await message.reply(tiny("❌ I could not read that image. Try another one."))
    uid = message.from_user.id
    await db.set_asset(uid, "logo", data)
    await db.update(uid, {"watermark.logo": True, "watermark.enabled": True})
    await _done(message, state, bot, "wm")


@Client.on_message(filters.private & OWNER & in_state(S.prefix) & filters.text, group=1)
async def got_prefix(bot: Client, message: Message):
    state = sessions.get(message.from_user.id).fsm
    val = message.text.strip()
    if not val or len(val) > 64:
        return await message.reply(tiny("❌ Prefix must be 1-64 characters."))
    await db.update(message.from_user.id, {"prefix.text": val, "prefix.enabled": True})
    await _done(message, state, bot, "prefix")


@Client.on_message(filters.private & OWNER & in_state(S.rename) & filters.text, group=1)
async def got_rename(bot: Client, message: Message):
    state = sessions.get(message.from_user.id).fsm
    val = message.text.strip()
    if not rn.PLACEHOLDER.search(val):
        return await message.reply(tiny(
            "❌ Include at least one placeholder: ")
            + "<code>&#123;Season Episode&#125;</code> <code>&#123;quality&#125;</code> "
              "<code>&#123;name&#125;</code>")
    if len(val) > 150:
        return await message.reply(tiny("❌ Format is too long (max 150 characters)."))
    await db.update(message.from_user.id, {"rename.format": val, "rename.enabled": True})
    await _done(message, state, bot, "rename")


@Client.on_message(filters.private & OWNER & in_state(S.meta) & filters.text, group=1)
async def got_meta(bot: Client, message: Message):
    state = sessions.get(message.from_user.id).fsm
    field = (await state.get_data()).get("field")
    val = message.text.strip()
    if field not in (*META_FIELDS, "all") or not val or len(val) > 100:
        return await message.reply(tiny("❌ Invalid value (max 100 characters)."))
    val = "" if val == "-" else val
    fields = META_FIELDS if field == "all" else (field,)
    await db.update(message.from_user.id,
                    {f"metadata.{k}": val for k in fields} | {"metadata.enabled": True})
    await _done(message, state, bot, "meta")


@Client.on_message(filters.private & OWNER & in_state(S.wm_text) & filters.text, group=1)
async def got_wm_text(bot: Client, message: Message):
    state = sessions.get(message.from_user.id).fsm
    val = message.text.strip()
    if not val or len(val) > 60:
        return await message.reply(tiny("❌ Watermark text must be 1-60 characters."))
    await db.update(message.from_user.id, {"watermark.text": val, "watermark.enabled": True})
    await _done(message, state, bot, "wm")


@Client.on_message(filters.private & OWNER & in_state(S.channel), group=1)
async def got_channel(bot: Client, message: Message):
    state = sessions.get(message.from_user.id).fsm
    origin = getattr(message, "forward_origin", None)
    fwd = getattr(origin, "chat", None) or getattr(message, "forward_from_chat", None)
    target = fwd.id if fwd else (message.text or "").strip()
    if isinstance(target, str) and target.lstrip("-").isdigit():
        target = int(target)
    if not target:
        return await message.reply(tiny("❌ Forward a channel message or send the channel ID."))
    try:
        chat = await bot.get_chat(target)
        me = await bot.get_chat_member(chat.id, "me")
    except Exception:
        return await message.reply(tiny("❌ I can't access that chat. Add me as an admin first."))
    status = str(me.status).upper()
    if "ADMIN" not in status and "OWNER" not in status:
        return await message.reply(tiny("❌ I need admin rights with permission to post there."))
    if not await may_use_channel(bot, chat.id, message.from_user.id):
        return await message.reply(tiny("❌ You must be an admin of that channel too."))
    await db.update(message.from_user.id, {"channel.id": chat.id, "channel.title": chat.title or "",
                                           "channel.enabled": True})
    await _done(message, state, bot, "channel")


@Client.on_message(filters.private & OWNER & any_state, group=1)
async def bad_input(bot: Client, message: Message):
    await message.reply(tiny("❌ That is not what I expected. Send the requested value or tap Cancel."))
