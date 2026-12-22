"""/custom_leech - reply to the FIRST file, then Start (normal batch) or Add Sequence.

Sequence format:  S01E01/3/480p,720p,1080p
  -> files 1-3 are S01 E01 (480p, 720p, 1080p), files 4-6 are S01 E02, and so on.
Names come from the order the files were sent; old file names are not read."""
import re
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from pyrogram import Client, filters
from pyrogram.types import CallbackQuery, Message

import config
from database.setting_info import db
from handler.batch import run_queue
from helper import rename as rn
from helper.access import OWNER, in_state
from helper.media import extract_media
from helper.progress import human_size
from helper.session import sessions
from helper.ui import btn, cancel_kb, kb, tiny, tl

STATE = "custom_sequence"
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


@dataclass
class Job:
    items: list
    panel_id: int = 0
    seq: Sequence | None = None


JOBS: dict[int, Job] = {}  # user_id -> pending /custom_leech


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
    used = {k.lower() for k in rn.PLACEHOLDER.findall(fmt)}
    # never lose the episode or quality just because the saved format lacks it
    if not used & {"season episode", "episode"}:
        fmt += " {Season Episode}"
    if seq.qualities and "quality" not in used:
        fmt += " {quality}"
    return fmt


def build_names(settings: dict, seq: Sequence, items: list) -> dict[int, str]:
    """message_id -> new name (without extension, before prefix)."""
    fmt, names = _template(settings, seq), {}
    for i, media in enumerate(items):
        season, episode, quality = seq.slot(i)
        s = f"{season:0{seq.season_width}d}"
        e = f"{episode:0{seq.episode_width}d}"
        values = {"season episode": f"S{s} E{e}", "season": s, "episode": e,
                  "quality": quality, "name": Path(media.name).stem}
        out = rn.PLACEHOLDER.sub(lambda m: values[m.group(1).lower()], fmt)
        names[media.message_id] = re.sub(r"\s+", " ", out).strip()
    return names


# ── panels ──────────────────────────────────────────────────────────────
def _summary_text(items: list) -> str:
    text = tl("<b>🎬 Custom Leech Ready</b>\n\n<b>Total Files:</b> {n}\n<b>Total Size:</b> {size}\n\n"
              "<b>Start</b> uses your saved settings.\n"
              "<b>Add Sequence</b> numbers the files in the order you sent them.",
              n=len(items), size=human_size(sum(m.size for m in items)))
    if len(items) >= config.MAX_BATCH_FILES:
        text += "\n\n" + tl("⚠️ Limited to {n} files per run.", n=config.MAX_BATCH_FILES)
    return text


def _summary_kb():
    return kb([btn("Start", "cl:start"), btn("Add Sequence", "cl:seq")],
              [btn("Cancel", "cl:cancel")])


def _ask_text(error: str = "") -> str:
    text = tl("<b>🔢 Add Sequence</b>\n\nSend: season and first episode / files per episode / qualities\n\n"
              "Example:\n<code>{a}</code>\n\nWithout qualities:\n<code>{b}</code>",
              a="S01E01/3/480p,720p,1080p", b="S01E01/1")
    return (tl("❌ {e}", e=error) + "\n\n" + text) if error else text


def _ask_kb():
    return kb([btn("Back", "cl:back"), btn("Cancel", "cl:cancel")])


async def _preview_text(uid: int, job: Job) -> str:
    s, seq, items = await db.get(uid), job.seq, job.items
    names = build_names(s, seq, items)
    prefix = s["prefix"]["text"] if s["prefix"]["enabled"] else ""

    def line(i: int) -> str:
        media = items[i]
        stem = names[media.message_id]
        if prefix:
            stem = rn.apply_prefix(prefix, stem)
        final = rn.finalize(stem, Path(media.name).suffix)
        if len(final) > 70:
            final = final[:35] + "…" + final[-34:]
        return tl("{i}. <code>{n}</code>", i=i + 1, n=final)

    total = len(items)
    lines = [line(i) for i in range(min(total, PREVIEW_LINES))]
    if total > PREVIEW_LINES:
        if total > PREVIEW_LINES + 1:
            lines.append("…")
        lines.append(line(total - 1))

    episodes = -(-total // seq.per_episode)
    text = tl("<b>👀 Preview</b>\n\n<b>Files:</b> {n}\n<b>Episodes:</b> {eps}\n"
              "<b>Per Episode:</b> {per}", n=total, eps=episodes, per=seq.per_episode)
    text += "\n\n" + "\n".join(lines)
    if total % seq.per_episode:
        text += "\n\n" + tl("⚠️ The last episode has only {n} of {per} files. Check for a missing file.",
                            n=total % seq.per_episode, per=seq.per_episode)
    if not (s["rename"]["enabled"] and s["rename"]["format"]):
        text += "\n\n" + tl("ℹ️ Rename is off, so a basic name is used.")
    if seq.per_episode > 1 and not seq.qualities:
        text += "\n\n" + tl("⚠️ No qualities given, so files of one episode share a name.")
    return text


def _preview_kb():
    return kb([btn("Start", "cl:start"), btn("Change Sequence", "cl:seq")],
              [btn("Cancel", "cl:cancel")])


# ── handlers ────────────────────────────────────────────────────────────
@Client.on_message(filters.command("custom_leech") & filters.private & OWNER)
async def cmd_custom_leech(bot: Client, message: Message):
    uid = message.from_user.id
    session = sessions.get(uid)
    first = message.reply_to_message
    if first is None or extract_media(first) is None:
        return await message.reply(tiny("Send your files first, then reply to the first file with /custom_leech."))
    if session.lock.locked():
        return await message.reply(tiny("⏳ Another task is running. Wait for it or cancel it."))

    session.remember(extract_media(first))
    items = [m for mid, m in sorted(session.buffer.items()) if mid >= first.id]
    items = items[: config.MAX_BATCH_FILES]
    msg = await message.reply(_summary_text(items), reply_markup=_summary_kb())
    JOBS[uid] = Job(items=items, panel_id=msg.id)


@Client.on_callback_query(filters.regex(r"^cl:") & OWNER)
async def on_cb(bot: Client, call: CallbackQuery):
    uid, msg = call.from_user.id, call.message
    session = sessions.get(uid)
    action = call.data.split(":")[1]
    job = JOBS.get(uid)
    if job is None or job.panel_id != msg.id:
        return await call.answer(tiny("This panel expired. Use /custom_leech again."), show_alert=True)

    if action == "start":
        if session.lock.locked():
            return await call.answer(tiny("A task is already running."), show_alert=True)
        JOBS.pop(uid)  # blocks a double tap
        await session.fsm.clear()
        await call.answer()
        names = build_names(await db.get(uid), job.seq, job.items) if job.seq else None
        with suppress(Exception):
            await msg.edit_text(tiny("<b>Starting…</b>"), reply_markup=cancel_kb())
        await run_queue(bot, session, job.items, msg.chat.id, msg.id, names=names)
        return

    await call.answer()
    if action == "seq":
        await session.fsm.clear()
        await session.fsm.set_state(STATE)
        with suppress(Exception):
            await msg.edit_text(_ask_text(), reply_markup=_ask_kb())
    elif action == "back":
        await session.fsm.clear()
        job.seq = None
        with suppress(Exception):
            await msg.edit_text(_summary_text(job.items), reply_markup=_summary_kb())
    elif action == "cancel":
        JOBS.pop(uid, None)
        await session.fsm.clear()
        with suppress(Exception):
            await msg.edit_text(tiny("🚫 Custom leech cancelled."))


# Same group as the settings inputs. Plugins load alphabetically, so this is
# registered before setting.py's catch-all and wins for this state.
@Client.on_message(filters.private & OWNER & in_state(STATE) & filters.text, group=1)
async def got_sequence(bot: Client, message: Message):
    uid = message.from_user.id
    fsm = sessions.get(uid).fsm
    job = JOBS.get(uid)
    if job is None:
        await fsm.clear()
        return await message.reply(tiny("This request expired. Use /custom_leech again."))
    try:
        job.seq = parse_sequence(message.text)
    except ValueError as e:
        return await message.reply(_ask_text(str(e)))

    await fsm.clear()
    with suppress(Exception):
        await bot.delete_messages(message.chat.id, job.panel_id)
    msg = await message.reply(await _preview_text(uid, job), reply_markup=_preview_kb())
    job.panel_id = msg.id
