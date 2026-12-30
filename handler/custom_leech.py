"""/custom_leech - reply to the FIRST file, pick a channel, then Start or Add Sequence.

Sequence format:  S01E01/3/480p,720p,1080p
  -> files 1-3 are S01 E01 (480p, 720p, 1080p), files 4-6 are S01 E02, and so on.
Names come from the order the files were sent; old file names are not read."""
import re
from dataclasses import dataclass

from pyrogram import Client, filters
from pyrogram.types import CallbackQuery, Message

from database.setting_info import db
from handler.batch import (NAME_MAKERS, PREVIEWS, dest_label, next_step, open_draft,
                           rename_label, thumb_label)
from helper import rename as rn
from helper.access import OWNER, in_state
from helper.media import split_name
from helper.management import Draft, queue_of, with_rename
from helper.session import sessions
from helper.ui import btn, kb, tiny, tl

STATE = "custom_sequence"
STICKER_STATE = "custom_sticker"
EVERY_STATE = "custom_sticker_every"
MAX_EVERY = 100
DEFAULT_FORMAT = "{Season Episode} {quality}"  # used when Rename is off / empty
MAX_PER_EPISODE = 20
PREVIEW_LINES = 12
_START = re.compile(r"S\s*(\d{1,2})\s*E(?:P)?\s*(\d{1,4})", re.I)


@dataclass
class Sequence:
    season: int
    episode: int  # first episode
    per_episode: int
    qualities: list
    season_width: int  # keeps the zero padding you typed: S01E01 -> S01 E01
    episode_width: int

    def slot(self, index: int) -> tuple[int, int, str]:
        ep_offset, pos = divmod(index, self.per_episode)
        quality = self.qualities[pos] if self.qualities else ""
        return self.season, self.episode + ep_offset, quality


# ── parsing and naming ──────────────────────────────────────────────────
def parse_sequence(text: str) -> Sequence:
    """Raises ValueError with a message that is safe to show."""
    parts = [p.strip() for p in text.strip().split("/")]
    m = _START.fullmatch(parts[0])
    if not m or len(parts) > 3:
        raise ValueError("Wrong format.")

    count, raw = None, ""
    if len(parts) == 3:
        count, raw = parts[1], parts[2]
    elif len(parts) == 2:
        count, raw = (parts[1], "") if parts[1].isdigit() else (None, parts[1])

    qualities = [q.strip() for q in raw.split(",") if q.strip()]
    qualities = [f"{q}p" if q.isdigit() else re.sub(r"(?<=\d)P$", "p", q) for q in qualities]
    if any(len(q) > 20 for q in qualities):
        raise ValueError("A quality name is too long.")

    if count is None:
        per = len(qualities) or 1
    elif count.isdigit():
        per = int(count)
    else:
        raise ValueError("Files per episode must be a number.")
    if not 1 <= per <= MAX_PER_EPISODE:
        raise ValueError(f"Files per episode must be 1-{MAX_PER_EPISODE}.")
    if qualities and len(qualities) != per:
        raise ValueError(f"You set {per} files per episode but gave {len(qualities)} qualities.")

    return Sequence(int(m.group(1)), int(m.group(2)), per, qualities,
                    len(m.group(1)), len(m.group(2)))


def _template(settings: dict, seq: Sequence) -> str:
    r = settings["rename"]
    fmt = r["format"] if r["enabled"] and r["format"] else DEFAULT_FORMAT
    fmt, ext = rn.split_ext(fmt)  # keep ".mp3" etc. at the very end
    used = {k.lower() for k in rn.PLACEHOLDER.findall(fmt)}
    # never lose the episode or quality just because the saved format lacks it
    if not used & {"season episode", "episode"} and not rn.TOTAL.search(fmt):
        fmt += " {Season Episode}"
    if seq.qualities and "quality" not in used:
        fmt += " {quality}"
    return fmt + ext


def build_names(settings: dict, seq: Sequence, items: list) -> dict[int, str]:
    """message_id -> new name (without extension, before prefix)."""
    fmt, names = _template(settings, seq), {}
    for i, media in enumerate(items):
        season, episode, quality = seq.slot(i)
        s = f"{season:0{seq.season_width}d}"
        e = f"{episode:0{seq.episode_width}d}"
        values = {"season episode": f"S{s} E{e}", "season": s, "episode": e,
                  "quality": quality, "name": split_name(media)[0]}
        numbered = rn.expand_total(fmt, i // seq.per_episode)
        out = rn.PLACEHOLDER.sub(lambda m: values[m.group(1).lower()], numbered)
        names[media.message_id] = re.sub(r"\s+", " ", out).strip()
    return names


def _ask_text(error: str = "") -> str:
    text = tl("<b>🔢 Add Sequence</b>\n\nSend: season and first episode / files per episode / qualities\n\n"
              "Example:\n<code>{a}</code>\n\nWithout qualities:\n<code>{b}</code>",
              a="S01E01/3/480p,720p,1080p", b="S01E01/1")
    return (tl("❌ {e}", e=error) + "\n\n" + text) if error else text


def _ask_kb(draft_id: int):
    return kb([btn("Back", f"d:{draft_id}:back"), btn("Cancel", f"d:{draft_id}:cancel")])


async def _preview_text(draft: Draft) -> str:
    saved, seq, items = await db.get(draft.user_id), draft.seq, draft.items
    s = with_rename(saved, draft)
    names = build_names(s, seq, items)
    prefix = s["prefix"]["text"] if s["prefix"]["enabled"] else ""

    def line(i: int) -> str:
        media = items[i]
        stem, wanted = rn.split_ext(names[media.message_id])
        if prefix:
            stem = rn.apply_prefix(prefix, stem)
        final = rn.finalize(stem, wanted or split_name(media)[1])
        short = rn.fit_name(final)  # exactly the file name that will be uploaded
        mark = " ✂️" if short != final else ""
        return tl("{i}. <code>{n}</code>", i=i + 1, n=short) + mark

    total = len(items)
    lines = [line(i) for i in range(min(total, PREVIEW_LINES))]
    if total > PREVIEW_LINES:
        if total > PREVIEW_LINES + 1:
            lines.append("…")
        lines.append(line(total - 1))

    episodes = -(-total // seq.per_episode)
    text = tl("<b>👀 Preview</b>\n\n<b>Files:</b> {n}\n<b>Episodes:</b> {eps}\n"
              "<b>Per Episode:</b> {per}\n<b>Channel:</b> {ch}\n<b>Rename:</b> <code>{ren}</code>\n<b>Thumbnail:</b> {thumb}",
              n=total, eps=episodes, per=seq.per_episode, ch=await dest_label(draft, s),
              thumb=thumb_label(draft, s), ren=rename_label(draft, s))
    text += "\n" + (tl("<b>Sticker:</b> after every {n} files", n=draft.sticker_every)
                    if draft.sticker else tl("<b>Sticker:</b> none"))
    text += "\n\n" + "\n".join(lines)
    if "✂️" in text:
        text += "\n\n" + tl("✂️ Title shortened: Telegram keeps only {n} characters in a file name. "
                             "The caption stays full.", n=rn.MAX_FILE_NAME)
    over = rn.total_overflow(_template(s, seq), episodes - 1)
    if over:
        text += "\n\n" + tl("⚠️ {w}", w=over)
    if total % seq.per_episode:
        text += "\n\n" + tl("⚠️ The last episode has only {n} of {per} files. Check for a missing file.",
                            n=total % seq.per_episode, per=seq.per_episode)
    if not (s["rename"]["enabled"] and s["rename"]["format"]):
        text += "\n\n" + tl("ℹ️ Rename is off, so a basic name is used.")
    if seq.per_episode > 1 and not seq.qualities:
        text += "\n\n" + tl("⚠️ No qualities given, so files of one episode share a name.")
    return text


def _preview_kb(draft_id: int):
    d = f"d:{draft_id}"
    return kb([btn("Start", f"{d}:start"), btn("Change Sequence", f"{d}:seq")],
              [btn("Sticker", f"{d}:stk:ask"), btn("Cancel", f"{d}:cancel")])


def _sticker_panel(draft: Draft):
    d = f"d:{draft.id}:stk"
    return (tl("<b>🎟 Send the sticker</b> to post between files.\n\nOr tap No Sticker."),
            kb([btn("No Sticker", f"{d}:none"), btn("Back", f"d:{draft.id}:back")],
               [btn("Cancel", f"d:{draft.id}:cancel")]))


def _every_panel(draft: Draft):
    d, per = f"d:{draft.id}:stk", draft.seq.per_episode
    return (tl("<b>After how many files should I send it?</b>\n\nTap a button or send a number."),
            kb([btn(f"Each Episode ({per})", f"{d}:{per}")],
               [btn(str(n), f"{d}:{n}") for n in range(1, 7)],
               [btn("Change Sticker", f"{d}:ask"), btn("No Sticker", f"{d}:none")]))


async def _ask_sticker(uid: int, draft: Draft):
    fsm = sessions.get(uid).fsm
    await fsm.clear()
    await fsm.set_state(STICKER_STATE)
    await fsm.update_data(draft=draft.id)
    return _sticker_panel(draft)


# ── handlers ────────────────────────────────────────────────────────────
# Start / Cancel / channel / thumbnail buttons are handled in handler/batch.py.
NAME_MAKERS["custom"] = lambda settings, draft: build_names(settings, draft.seq, draft.items)


async def _preview(draft: Draft):
    return await _preview_text(draft), _preview_kb(draft.id)


PREVIEWS["custom"] = _preview


@Client.on_message(filters.command("custom_leech") & filters.private & OWNER)
async def cmd_custom_leech(bot: Client, message: Message):
    arg = message.command[1] if len(message.command) > 1 else ""
    await open_draft(message, "custom", "/custom_leech", int(arg) if arg.isdigit() else 0)


@Client.on_callback_query(filters.regex(r"^d:\d+:(seq|back)$") & OWNER)
async def cb_sequence(bot: Client, call: CallbackQuery):
    uid, msg = call.from_user.id, call.message
    _, draft_id, action = call.data.split(":")
    draft = queue_of(uid).drafts.get(int(draft_id))
    if draft is None:
        return await call.answer(tiny("This panel expired. Send the command again."), show_alert=True)
    await call.answer()
    fsm = sessions.get(uid).fsm
    await fsm.clear()
    if action == "seq":
        await fsm.set_state(STATE)
        await fsm.update_data(draft=draft.id)
        return await msg.edit_text(_ask_text(), reply_markup=_ask_kb(draft.id))
    draft.seq, draft.sticker, draft.sticker_every = None, "", 0
    text, markup = await next_step(draft)
    await msg.edit_text(text, reply_markup=markup)


# Same group as the settings inputs. Plugins load alphabetically, so this is
# registered before setting.py's catch-all and wins for this state.
@Client.on_message(filters.private & OWNER & in_state(STATE) & filters.text, group=1)
async def got_sequence(bot: Client, message: Message):
    uid = message.from_user.id
    fsm = sessions.get(uid).fsm
    draft = queue_of(uid).drafts.get((await fsm.get_data()).get("draft"))
    if draft is None:
        await fsm.clear()
        return await message.reply(tiny("This request expired. Send the command again."))
    try:
        draft.seq = parse_sequence(message.text)
    except ValueError as e:
        return await message.reply(_ask_text(str(e)))
    text, markup = await _ask_sticker(uid, draft)
    await message.reply(text, reply_markup=markup)


@Client.on_callback_query(filters.regex(r"^d:\d+:stk:(ask|none|\d+)$") & OWNER)
async def cb_sticker(bot: Client, call: CallbackQuery):
    uid, msg = call.from_user.id, call.message
    _, draft_id, _, value = call.data.split(":")
    draft = queue_of(uid).drafts.get(int(draft_id))
    if draft is None or draft.seq is None:
        return await call.answer(tiny("This panel expired. Send the command again."), show_alert=True)
    await call.answer()
    if value == "ask":
        text, markup = await _ask_sticker(uid, draft)
    else:
        await sessions.get(uid).fsm.clear()
        if value == "none":
            draft.sticker, draft.sticker_every = "", 0
        elif draft.sticker:
            draft.sticker_every = int(value)
        text, markup = await next_step(draft)
    await msg.edit_text(text, reply_markup=markup)


# group 0 + stop_propagation: must run before setting.py's catch-all in group 1.
@Client.on_message(filters.private & OWNER & (in_state(STICKER_STATE) | in_state(EVERY_STATE)), group=0)
async def got_sticker(bot: Client, message: Message):
    uid = message.from_user.id
    fsm = sessions.get(uid).fsm
    draft = queue_of(uid).drafts.get((await fsm.get_data()).get("draft"))
    if draft is None or draft.seq is None:
        await fsm.clear()
        await message.reply(tiny("This request expired. Send the command again."))
    elif message.sticker:  # also lets you swap the sticker at the number step
        draft.sticker = message.sticker.file_id
        await fsm.set_state(EVERY_STATE)
        text, markup = _every_panel(draft)
        await message.reply(text, reply_markup=markup)
    elif fsm.name == EVERY_STATE:
        value = (message.text or "").strip()
        if value.isdecimal() and 1 <= int(value) <= MAX_EVERY:
            draft.sticker_every = int(value)
            await fsm.clear()
            text, markup = await next_step(draft)
            await message.reply(text, reply_markup=markup)
        else:
            await message.reply(tl("❌ Send a number from 1 to {n}.", n=MAX_EVERY))
    else:
        text, markup = _sticker_panel(draft)
        await message.reply(text, reply_markup=markup)
    message.stop_propagation()
