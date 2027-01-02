"""/post - reply to a photo, build caption + URL buttons, publish to main channels."""
import asyncio
import logging
import re
from contextlib import suppress
from dataclasses import dataclass, field
from itertools import count

from pyrogram import Client, filters
from pyrogram.enums import MessageEntityType, ParseMode
from pyrogram.errors import FloodWait, RPCError
from pyrogram.types import (CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message,
                            MessageEntity)

from database.setting_info import db
from helper import saved_post
from helper.access import OWNER
from helper.session import sessions
from helper.ui import _TABLE as SMALL_CAPS, btn, kb, tiny, tl

log = logging.getLogger(__name__)
MAX_CAPTION = 1024
MAX_BUTTONS = 20
MAX_PER_ROW = 8
MAX_POSTS = 10  # drafts kept in memory
MAX_BUTTON_SETS = 6
STYLES = (("tiny", "Tiny"), ("bold", "Bold"), ("italic", "Italic"))
# never restyled: changing these letters would break them
_KEEP_TYPES = {"URL", "MENTION", "HASHTAG", "CASHTAG", "EMAIL", "BOT_COMMAND", "CODE", "PRE",
               "CUSTOM_EMOJI"}
_ids = count(1)


@dataclass
class Post:
    id: int
    photo: str  # file_id
    caption: str = ""
    entities: list | None = None  # keeps quote / bold / fonts exactly as sent
    rows: list = field(default_factory=list)  # [[(name, url), ...], ...]
    selected: set = field(default_factory=set)  # multi post choice
    posted: set = field(default_factory=set)  # channel ids already posted to
    preview_id: int = 0
    panel_id: int = 0
    ready: bool = False  # first setup finished
    sending: bool = False
    owner: int = 0  # only this user may use the post
    raw: str = ""  # caption as sent, before styling
    raw_entities: list | None = None
    styles: set = field(default_factory=set)
    sticker: dict | None = None  # sent last
    extras: list = field(default_factory=list)  # other things, sent after the post


POSTS: dict[int, Post] = {}


# ── parsing ─────────────────────────────────────────────────────────────
def clean_url(url: str) -> str:
    url = url.strip()
    if re.match(r"(?i)(t\.me|telegram\.me|www\.)", url):
        url = "https://" + url
    if not re.fullmatch(r"(?i)(https?://[^\s/]+\.[^\s]+|tg://\S+)", url):
        raise ValueError(f"Invalid URL: {url[:60]}")
    return url


def parse_names(text: str):
    """('names', [...]) or ('pairs', [(name, url)]) when every line is 'Name - URL'."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not 1 <= len(lines) <= MAX_BUTTONS:
        raise ValueError(f"Send 1 to {MAX_BUTTONS} buttons, one per line.")
    pairs = [re.fullmatch(r"(.+?)\s+[-|]\s+((?:https?://|tg://|t\.me/)\S+)", ln, re.I) for ln in lines]
    result = [(m[1], clean_url(m[2])) for m in pairs] if all(pairs) else lines
    if any(len(x[0] if isinstance(x, tuple) else x) > 64 for x in result):
        raise ValueError("A button name is too long (max 64 characters).")
    return ("pairs" if all(pairs) else "names"), result


def parse_urls(text: str, names: list) -> list:
    urls = text.split()
    if len(urls) != len(names):
        raise ValueError(f"You have {len(names)} buttons but sent {len(urls)} URLs.")
    return [(n, clean_url(u)) for n, u in zip(names, urls)]


def parse_layout(text: str, total: int) -> list[int]:
    """'[1row/1button/2row/2button]' -> [1, 2]. The short form '1/2' also works."""
    body = text.strip().strip("[]").lower().replace(" ", "")
    if re.fullmatch(r"(\d+rows?/\d+buttons?/?)+", body):
        found = re.findall(r"(\d+)rows?/(\d+)buttons?", body)
        if [int(r) for r, _ in found] != list(range(1, len(found) + 1)):
            raise ValueError("Number the rows in order: 1row, 2row, 3row …")
        sizes = [int(n) for _, n in found]
    elif re.fullmatch(r"\d+(/\d+)*", body):
        sizes = [int(n) for n in body.split("/")]
    else:
        raise ValueError("Wrong layout format.")
    if any(not 1 <= n <= MAX_PER_ROW for n in sizes):
        raise ValueError(f"Each row needs 1 to {MAX_PER_ROW} buttons.")
    if sum(sizes) != total:
        raise ValueError(f"The layout holds {sum(sizes)} buttons, but you have {total}.")
    return sizes


def build_rows(buttons: list, sizes: list[int]) -> list:
    it = iter(buttons)
    return [[next(it) for _ in range(n)] for n in sizes]


# ── caption styles ──────────────────────────────────────────────────────
def u16(text: str) -> int:
    """Telegram counts entity positions in UTF-16 units."""
    return len(text.encode("utf-16-le")) // 2


def tiny_caption(text: str, entities: list | None) -> str:
    """Small caps. Lengths don't change, so quote / link positions stay correct."""
    keep = [(e.offset, e.offset + e.length) for e in entities or [] if e.type.name in _KEEP_TYPES]
    keep += [(u16(text[:m.start()]), u16(text[:m.end()]))
             for m in re.finditer(r"(?:https?://|t\.me/|[@#])\S+", text)]
    out, pos = [], 0
    for ch in text:
        out.append(ch if any(a <= pos < b for a, b in keep) else ch.translate(SMALL_CAPS))
        pos += u16(ch)
    return "".join(out)


def styled(post: "Post") -> tuple[str, list | None]:
    text = tiny_caption(post.raw, post.raw_entities) if "tiny" in post.styles else post.raw
    entities = list(post.raw_entities or [])
    for name, kind in (("bold", MessageEntityType.BOLD), ("italic", MessageEntityType.ITALIC)):
        if name in post.styles:  # added on top, so quotes stay as they are
            entities.append(MessageEntity(type=kind, offset=0, length=u16(text)))
    return text, entities or None


def _style_panel(post: "Post") -> tuple[str, dict]:
    """The message itself is the preview of the styled caption."""
    text, entities = styled(post)
    p = f"p:{post.id}"
    rows = [[btn(("✅ " if key in post.styles else "") + label, f"{p}:sty:{key}") for key, label in STYLES],
            [btn("Done", f"{p}:sty:done"),
             btn("Back", f"{p}:menu") if post.ready else btn("Cancel", f"{p}:close")]]
    extra = {"entities": entities} if entities else {"parse_mode": ParseMode.DISABLED}
    return text, {"reply_markup": kb(*rows), **extra}


# ── saved button names ──────────────────────────────────────────────────
async def save_button_names(uid: int, names: list[str]) -> None:
    sets = (await db.get(uid))["button_sets"]
    await db.update(uid, {"button_sets": ([names] + [s for s in sets if s != names])[:MAX_BUTTON_SETS]})


# ── sending and panels ──────────────────────────────────────────────────
async def send_post(bot: Client, chat_id: int, post: Post):
    # Button names are used exactly as typed (no small-caps styling).
    markup = InlineKeyboardMarkup(
        [[InlineKeyboardButton(n, url=u) for n, u in row] for row in post.rows]) if post.rows else None
    extra = ({"caption_entities": post.entities} if post.entities
             else {"parse_mode": ParseMode.DISABLED})
    return await bot.send_photo(chat_id, post.photo, caption=post.caption,
                                reply_markup=markup, **extra)


def _menu(post: Post):
    p = f"p:{post.id}"
    text = tiny("<b>📝 Your post is ready.</b> Choose an action:")
    rows = []
    if post.sticker or post.extras:
        text += "\n" + tl("Sent after the post: {s}{n} other message(s)",
                          s="1 sticker, " if post.sticker else "", n=len(post.extras))
        rows.append([btn("Remove Extras", f"{p}:noextra")])
    return (text,
            kb([btn("Post to Channel", f"{p}:single"), btn("Multi Post", f"{p}:multi")],
               [btn("Change Caption", f"{p}:caption"), btn("Change Image", f"{p}:image")],
               [btn("Change Button", f"{p}:buttons"), btn("Add Sticker", f"{p}:addsticker")],
               [btn("Close", f"{p}:close")], *rows))


async def show(bot: Client, chat_id: int, post: Post) -> None:
    """(Re)send the preview with the control panel under it."""
    old = [i for i in (post.preview_id, post.panel_id) if i]
    try:
        preview = await send_post(bot, chat_id, post)
    except RPCError as e:
        log.warning("preview failed: %s", e)
        await bot.send_message(chat_id, tl("❌ Telegram rejected the post: {e}\n\nChange the buttons "
                                           "or caption.", e=str(e)[:150]))
        post.preview_id = 0
    else:
        post.preview_id = preview.id
    text, markup = _menu(post)
    panel = await bot.send_message(chat_id, text, reply_markup=markup)
    post.panel_id, post.ready = panel.id, True
    if old:
        with suppress(Exception):
            await bot.delete_messages(chat_id, old)


def _channel_button(post: Post, channel: dict, data: str, mark: str = "") -> list:
    done = " ✔ posted" if channel["id"] in post.posted else ""
    return [InlineKeyboardButton(f"{mark}{channel['title']}"[:50] + done, callback_data=data)]


def _single_list(post: Post, channels: list):
    rows = [_channel_button(post, c, f"p:{post.id}:one:{c['id']}", "📣 ") for c in channels]
    rows.append([btn("Back", f"p:{post.id}:menu")])
    return tiny("<b>Which channel do you want to post to?</b>"), kb(*rows)


def _confirm(post: Post, chosen: list, back: str):
    text = tl("<b>Post to these channels?</b>\n\n{list}",
              list="\n".join(f"• {c['title']}" for c in chosen))
    if post.posted & {c["id"] for c in chosen}:
        text += tiny("\n\n⚠️ Already posted to at least one of these.")
    p = f"p:{post.id}"
    return text, kb([btn("Post", f"{p}:go"), btn("Back", back)], [btn("Cancel", f"{p}:menu")])


def _multi_list(post: Post, channels: list):
    p = f"p:{post.id}"
    rows = [_channel_button(post, c, f"{p}:tog:{c['id']}",
                            "✅ " if c["id"] in post.selected else "⬜ ") for c in channels]
    rows.append([btn("Select All", f"{p}:all"), btn(f"Send ({len(post.selected)})", f"{p}:review")])
    rows.append([btn("Back", f"{p}:menu")])
    return tiny("<b>Select the channels:</b>"), kb(*rows)


PROMPTS = {
    "sticker": "<b>🎟 Send the sticker.</b>\n\nIt is posted after your post.",
    "extra": "<b>Anything else to send with this post?</b>\n\nSend it now, or tap Done.",
    "caption": "<b>✏️ Send the caption.</b>\n\nFormatting (quote, bold, link …) is kept exactly.",
    "image": "<b>🖼 Send the new image</b> (as a photo).",
    "names": "<b>🔘 Send the button names</b>, one per line.\n\nShortcut: one <code>Name - URL</code> per line.",
    "urls": "<b>🔗 Send the URLs</b>, one per line, in the same order:\n\n{names}",
    "layout": "<b>📐 Send the layout</b> for {n} buttons.\n\nExample:\n<code>{ex}</code>",
}


def _prompt(post: Post, step: str, names: list | None = None, error: str = "", saved: list = ()):
    values = {}
    if step == "urls":
        values["names"] = "\n".join(f"{i}. {n}" for i, n in enumerate(names, 1))
    if step == "layout":
        n = len(names)
        ex = f"[1row/1button/2row/{n - 1}button]" if 2 <= n <= 9 else f"[1row/{min(n, 8)}button]"
        values.update(n=n, ex=ex if n <= 9 else "2/2/2")
    text = tl(PROMPTS[step], **values)
    if error:
        text = tl("❌ {e}", e=error) + "\n\n" + text
    p = f"p:{post.id}"
    row = []
    if step in ("caption", "names"):
        row.append(btn("No Caption" if step == "caption" else "No Buttons", f"{p}:skip:{step}"))
    if step == "layout":
        row.append(btn("One Per Row", f"{p}:skip:layout"))
    if step == "extra":
        row.append(btn("Done", f"{p}:menu"))
    else:
        row.append(btn("Back", f"{p}:menu") if post.ready else btn("Cancel", f"{p}:close"))
    rows = []
    if step == "names" and saved:
        rows = [[InlineKeyboardButton(("⭐ " + ", ".join(s))[:60], callback_data=f"{p}:saved:{i}")]
                for i, s in enumerate(saved)]
        rows.append([btn("Forget Saved Names", f"{p}:forget")])
    return text, kb(*rows, row)


async def _ask(uid: int, post: Post, step: str, **data) -> tuple:
    """Set the input state and return the (text, keyboard) question for it."""
    fsm = sessions.get(uid).fsm
    await fsm.clear()
    await fsm.set_state(f"post_{step}")
    await fsm.update_data(post=post.id, **data)
    saved = (await db.get(uid))["button_sets"] if step == "names" else []
    return _prompt(post, step, data.get("names"), saved=saved)


async def _after(bot: Client, message: Message, uid: int, post: Post) -> None:
    """A step is finished: show the (updated) post."""
    await sessions.get(uid).fsm.clear()
    await show(bot, message.chat.id, post)


# ── handlers ────────────────────────────────────────────────────────────
@Client.on_message(filters.command("post") & filters.private & OWNER)
async def cmd_post(bot: Client, message: Message):
    uid = message.from_user.id
    source = message.reply_to_message
    if source is None or not source.photo:
        return await message.reply(tiny("Send an image (as a photo), then reply to it with /post."))
    while len(POSTS) >= MAX_POSTS:
        POSTS.pop(next(iter(POSTS)))
    post = Post(next(_ids), source.photo.file_id, owner=uid)
    POSTS[post.id] = post
    text, markup = await _ask(uid, post, "caption")
    await message.reply(text, reply_markup=markup)


@Client.on_callback_query(filters.regex(r"^p:\d+:") & OWNER)
async def on_cb(bot: Client, call: CallbackQuery):
    uid, msg = call.from_user.id, call.message
    _, post_id, action, *arg = call.data.split(":")
    post = POSTS.get(int(post_id))
    if post is None or post.owner != uid:
        return await call.answer(tiny("This post expired. Use /post again."), show_alert=True)
    fsm = sessions.get(uid).fsm
    channels = (await db.get(uid))["main_channels"]

    async def edit(text, markup):
        with suppress(Exception):
            await msg.edit_text(text, reply_markup=markup)

    if action in ("single", "multi") and not channels:
        return await call.answer(tiny("Add a channel with /main_channel first."), show_alert=True)

    if action == "close":
        await call.answer()
        POSTS.pop(post.id, None)
        await fsm.clear()
        with suppress(Exception):
            await bot.delete_messages(msg.chat.id, [i for i in (post.preview_id, msg.id) if i])
        return
    if action == "menu":
        await call.answer()
        await fsm.clear()
        return await edit(*_menu(post))
    if action in ("caption", "image", "buttons"):
        await call.answer()
        return await edit(*await _ask(uid, post, "names" if action == "buttons" else action))
    if action == "sty":
        await call.answer()
        if arg[0] != "done":
            post.styles ^= {arg[0]}
            text, extra = _style_panel(post)
            with suppress(Exception):
                await msg.edit_text(text, **extra)
            return
        post.caption, post.entities = styled(post)
        if not post.ready:
            return await edit(*await _ask(uid, post, "names"))
        with suppress(Exception):
            await msg.delete()
        return await show(bot, msg.chat.id, post)
    if action == "saved":
        sets = (await db.get(uid))["button_sets"]
        if int(arg[0]) >= len(sets):
            return await call.answer(tiny("Those names are gone."), show_alert=True)
        await call.answer()
        await save_button_names(uid, sets[int(arg[0])])  # most recent first
        return await edit(*await _ask(uid, post, "urls", names=sets[int(arg[0])]))
    if action == "forget":
        await db.update(uid, {"button_sets": []})
        await call.answer(tiny("Saved names removed."))
        return await edit(*await _ask(uid, post, "names"))
    if action == "addsticker":
        await call.answer()
        return await edit(*await _ask(uid, post, "sticker"))
    if action == "noextra":
        await call.answer()
        post.sticker, post.extras = None, []
        return await edit(*_menu(post))
    if action == "skip":
        await call.answer()
        if arg[0] == "caption":
            post.caption, post.entities = "", None
            if not post.ready:
                return await edit(*await _ask(uid, post, "names"))
        elif arg[0] == "names":
            post.rows = []
        else:  # one button per row
            buttons = (await fsm.get_data()).get("buttons")
            if not buttons:
                return
            post.rows = [[b] for b in buttons]
        await fsm.clear()
        return await show(bot, msg.chat.id, post)

    known = {str(c["id"]): c for c in channels}
    if action == "single":
        post.selected = set()
        if len(channels) > 1:
            await call.answer()
            return await edit(*_single_list(post, channels))
        action, arg = "one", [str(channels[0]["id"])]

    if action == "one":
        await call.answer()
        chan = known.get(arg[0])
        if chan is None:
            return await edit(*_single_list(post, channels))
        back = f"p:{post.id}:single" if len(channels) > 1 else f"p:{post.id}:menu"
        post.selected = {chan["id"]}
        return await edit(*_confirm(post, [chan], back))

    if action in ("multi", "tog", "all"):
        await call.answer()
        if action == "multi":
            post.selected = set()
        elif action == "all":
            post.selected = {c["id"] for c in channels}
        elif arg[0] in known:
            post.selected ^= {known[arg[0]]["id"]}
        return await edit(*_multi_list(post, channels))

    chosen = [c for c in channels if c["id"] in post.selected]
    if action == "review":
        if not chosen:
            return await call.answer(tiny("Select at least one channel."), show_alert=True)
        await call.answer()
        return await edit(*_confirm(post, chosen, f"p:{post.id}:back"))
    if action == "back":
        await call.answer()
        return await edit(*_multi_list(post, channels))

    if action == "go":
        if post.sending or not chosen:  # double tap, or the choice is no longer valid
            return await call.answer()
        post.sending = True
        await call.answer()
        await edit(tiny("📤 Posting…"), None)
        post.selected = set()
        results = []
        try:
            for chan in chosen:
                error = await _publish(bot, chan["id"], post)
                if error is None:
                    post.posted.add(chan["id"])
                results.append(f"✅ {chan['title']}" if error is None else f"❌ {chan['title']}: {error}")
        finally:
            post.sending = False
        text, markup = _menu(post)
        await edit(tl("{r}", r="\n".join(results)) + "\n\n" + text, markup)


async def _publish(bot: Client, chat_id: int, post: Post) -> str | None:
    """None on success, otherwise a short error."""
    for attempt in (1, 2):
        try:
            await send_post(bot, chat_id, post)
            break
        except FloodWait as e:
            if attempt == 2 or e.value > 90:
                return f"flood wait {e.value}s, try later"
            await asyncio.sleep(e.value + 1)
        except Exception as e:
            log.warning("post to %s failed: %s", chat_id, e)
            return str(e)[:100]
    try:  # other things first, the sticker last
        for item in post.extras + ([post.sticker] if post.sticker else []):
            await saved_post.send(bot, chat_id, item)
    except Exception as e:
        log.warning("extras to %s failed: %s", chat_id, e)
        post.posted.add(chat_id)  # the post itself is already there
        return f"post sent, but an extra failed: {str(e)[:80]}"
    return None


async def _post_state(_, __, m) -> bool:
    if not m.from_user:
        return False
    fsm = sessions.get(m.from_user.id).fsm
    if m.text and m.text.startswith("/"):  # commands are never treated as input
        return False
    return (fsm.name or "").startswith("post_")


# group 0 + stop_propagation: must run before setting.py's catch-all in group 1.
@Client.on_message(filters.private & OWNER & filters.create(_post_state), group=0)
async def got_input(bot: Client, message: Message):
    uid = message.from_user.id
    fsm = sessions.get(uid).fsm
    step, data = fsm.name.removeprefix("post_"), await fsm.get_data()
    post = POSTS.get(data.get("post"))
    if post is None:
        await fsm.clear()
        await message.reply(tiny("This post expired. Use /post again."))
        message.stop_propagation()
    try:
        if step == "sticker":
            if not message.sticker:
                raise ValueError("Please send a sticker.")
            post.sticker = saved_post.capture(message)
            text, markup = await _ask(uid, post, "extra")
            await message.reply(text, reply_markup=markup)
        elif step == "extra":
            if len(post.extras) >= 5:
                raise ValueError("That is the maximum. Tap Done.")
            post.extras.append(saved_post.capture(message))
            text, markup = await _ask(uid, post, "extra")
            await message.reply(text, reply_markup=markup)
        elif step == "image":
            if not message.photo:
                raise ValueError("Please send it as a photo, not as a file.")
            post.photo = message.photo.file_id
            await _after(bot, message, uid, post)
        else:
            raw = message.text or message.caption
            if not raw:
                raise ValueError("Please send text.")
            if step == "caption":
                if len(str(raw).encode("utf-16-le")) // 2 > MAX_CAPTION:
                    raise ValueError(f"Caption is too long (max {MAX_CAPTION} characters).")
                post.raw, post.styles = str(raw), set()
                post.raw_entities = list(message.entities or message.caption_entities or []) or None
                await fsm.clear()
                text, extra = _style_panel(post)
                await message.reply(text, **extra)
            elif step == "names":
                kind, items = parse_names(str(raw))
                await save_button_names(uid, [n for n, _ in items] if kind == "pairs" else items)
                if kind == "pairs":
                    text, markup = await _ask(uid, post, "layout", names=[n for n, _ in items], buttons=items)
                else:
                    text, markup = await _ask(uid, post, "urls", names=items)
                await message.reply(text, reply_markup=markup)
            elif step == "urls":
                buttons = parse_urls(str(raw), data["names"])
                text, markup = await _ask(uid, post, "layout", names=data["names"], buttons=buttons)
                await message.reply(text, reply_markup=markup)
            else:  # layout: the old buttons stay until the new ones are complete
                sizes = parse_layout(str(raw), len(data["buttons"]))
                post.rows = build_rows(data["buttons"], sizes)
                await _after(bot, message, uid, post)
    except ValueError as e:
        saved = (await db.get(uid))["button_sets"] if step == "names" else []
        text, markup = _prompt(post, step, data.get("names"), error=str(e), saved=saved)
        await message.reply(text, reply_markup=markup)
    message.stop_propagation()
