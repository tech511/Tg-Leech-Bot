"""Multi-task manager: drafts (being set up), tasks (started) and the scheduler.

Each task works on ONE file at a time, in order. Several tasks run side by side while
their current files fit the size limit (helper/session.py: gate). A task marked
"first" always gets room before the others.

Safety rule: once a task starts, its files, names, channel, settings and thumbnail
are fixed. Two tasks for the same channel never run at once, so posts don't mix."""
import asyncio
import logging
import random
from contextlib import suppress
from dataclasses import dataclass, field
from itertools import count
from pathlib import Path

from pyrogram import Client
from pyrogram.errors import FloodWait

from database.setting_info import db
from helper import rename, saved_post
from helper.cleanup import sweep
from helper.media import split_name
from helper.pipeline import run_one
from helper.progress import human_time
from helper.session import gate, sessions
from helper.ui import btn, kb, tl

log = logging.getLogger(__name__)
MAX_DRAFTS = 20
MAX_SKIPS = 2  # then a big file is no longer overtaken
_ids = count(1)


@dataclass
class Draft:
    id: int
    user_id: int
    kind: str  # batch | custom
    items: list
    dest: int | None = None  # None = default (Settings channel, else this chat)
    dest_title: str = ""
    dest_chosen: bool = False
    thumb_mode: str | None = None  # None/default | none | custom
    seq: object = None  # custom_leech.Sequence
    rename_mode: str | None = None  # None/default | none | custom
    rename_format: str = ""  # typed for this task only, never saved
    sticker: str = ""  # file_id, kept in memory for this task only
    sticker_every: int = 0
    reuse: bool = False  # user chose files that are already in another task
    sticker2: str | None = None  # end / season sticker; None = not asked
    sticker2_mode: str | None = None  # end | season
    extra: bool | None = None  # send a random extra post at the end
    ask_extras: bool = False
    sticker3: str | None = None  # posted right after the 2nd sticker
    page: int = 0  # preview page


@dataclass
class Task:
    id: int
    items: tuple
    names: dict
    dest: int | None
    dest_title: str
    settings: dict
    thumb: Path | None
    chat_id: int
    status_id: int
    cancel: asyncio.Event = field(default_factory=asyncio.Event)
    index: int = 0
    done: int = 0
    failed: list = field(default_factory=list)
    seconds: float = 0.0
    sticker: str = ""
    sticker_every: int = 0
    group_uploads: int = 0  # files uploaded since the last sticker
    sticker2: str = ""
    sticker3: str = ""
    extra: bool = False
    ends1: set = field(default_factory=set)  # file counts after which sticker 1 goes
    ends2: set = field(default_factory=set)
    group2_uploads: int = 0
    sticker_error: str = ""
    uploaded: list = field(default_factory=list)  # source message_ids that succeeded
    user_id: int = 0
    priority: bool = False  # "finish this first"
    paused: bool = False  # takes effect after the file being processed
    running: bool = False
    skips: int = 0

    @property
    def target(self) -> int:
        """The chat this task's files go to."""
        channel = self.settings["channel"]
        return self.dest or (channel["id"] if channel["enabled"] else None) or self.chat_id

    @property
    def current_size(self) -> int:
        return self.items[min(self.index, len(self.items) - 1)].size


def thumb_path(user_id: int, draft_id: int) -> Path:
    """Temporary per-task thumbnail. Lives on disk only, never in the database."""
    folder = sessions.get(user_id).root / "task_thumbs"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{draft_id}.jpg"


def with_rename(settings: dict, draft: Draft) -> dict:
    """Settings as this task sees them: its own rename choice, the rest unchanged."""
    if draft.rename_mode == "none":
        return {**settings, "rename": {"enabled": False, "format": ""}}
    if draft.rename_mode == "custom":
        return {**settings, "rename": {"enabled": True, "format": draft.rename_format}}
    return settings


def total_names(settings: dict, items: list) -> dict[int, str]:
    """/batch with {total episode}: the number depends on the file's place in the task."""
    r = settings["rename"]
    if not (r["enabled"] and rename.TOTAL.search(r["format"])):
        return {}
    stems = [split_name(m)[0] for m in items]
    offsets = rename.batch_offsets([(s, m.caption) for s, m in zip(stems, items)])
    return {m.message_id: rename.apply_rename(rename.expand_total(r["format"], o), s, m.caption)
            for m, s, o in zip(items, stems, offsets)}


def _plan_stickers(task: Task, draft: Draft) -> None:
    """Work out after which files each sticker goes."""
    total = len(task.items)
    episodes, seasons = draft.seq.ends(total) if draft.seq else ({total}, {total})
    if task.sticker:
        if task.sticker_every == -1:
            task.ends1 = episodes
        else:  # every N files, counting again in each season
            start = 0
            for end in sorted(seasons):
                task.ends1 |= set(range(start + task.sticker_every, end + 1, task.sticker_every)) | {end}
                start = end
    task.sticker2, task.extra = draft.sticker2 or "", bool(draft.extra)
    if task.sticker2:
        task.sticker3 = draft.sticker3 or ""
        task.ends2 = seasons if draft.sticker2_mode == "season" else {total}


def task_kb(task_id: int):
    return kb([btn("Cancel Task", f"q:cancel:{task_id}")])


class Scheduler:
    """Decides which tasks (of all users) process a file right now."""
    def __init__(self) -> None:
        self.order: list[Task] = []  # least recently served first
        self.bot: Client | None = None
        self._jobs: set[asyncio.Task] = set()  # keeps references to running jobs

    def schedule(self) -> None:
        if self.bot is None or gate.waiting:  # a /leech is waiting for room
            return
        busy = {t.target for t in self.order if t.running}
        passed_over: list[Task] = []
        for task in sorted(self.order, key=lambda t: not t.priority):
            if (task.running or task.paused or task.cancel.is_set() or task.index >= len(task.items)
                    or not queue_of(task.user_id).ready or task.target in busy):
                continue
            if not gate.fits(task.current_size):
                if task.priority or task.skips >= MAX_SKIPS:
                    break  # let room build up for this one
                passed_over.append(task)
                continue
            cost = gate.take(task.current_size)
            task.running, task.skips = True, 0
            busy.add(task.target)
            for other in passed_over:
                other.skips += 1
            job = asyncio.create_task(self._run(task, cost))
            self._jobs.add(job)
            job.add_done_callback(self._jobs.discard)

    async def _run(self, task: Task, cost: int) -> None:
        """One file of one task."""
        queue = queue_of(task.user_id)
        try:
            await queue._safe_step(self.bot, task)
        finally:
            task.running = False
            if task in self.order:  # go to the back of the line
                self.order.remove(task)
                self.order.append(task)
            gate.release(cost)  # also starts whatever fits now
        if task.cancel.is_set() or task.index >= len(task.items):
            await queue._finish(self.bot, task)
        elif task.paused:
            queue._sync_lock()
            await queue._status(self.bot, task, "⏸ Paused - resume in /status")
        elif not task.running:
            await queue._status(self.bot, task, "⏸ Waiting for its turn")


scheduler = Scheduler()
gate.listeners.append(scheduler.schedule)


class UserQueue:
    def __init__(self, user_id: int) -> None:
        self.user_id = user_id
        self.drafts: dict[int, Draft] = {}
        self.tasks: dict[int, Task] = {}
        self.ready = False  # True while this queue holds the user's session lock
        self._holder: asyncio.Task | None = None

    @property
    def busy(self) -> bool:
        return bool(self.tasks)

    def claimed(self) -> set[int]:
        """message_ids that already belong to a running or waiting task."""
        return {m.message_id for t in self.tasks.values() for m in t.items}

    # ── drafts ──────────────────────────────────────────────────────────
    def new_draft(self, kind: str, items: list) -> Draft:
        while len(self.drafts) >= MAX_DRAFTS:
            self.drop_draft(next(iter(self.drafts)))
        draft = Draft(next(_ids), self.user_id, kind, list(items))
        self.drafts[draft.id] = draft
        return draft

    def drop_draft(self, draft_id: int) -> None:
        if self.drafts.pop(draft_id, None) is not None:
            thumb_path(self.user_id, draft_id).unlink(missing_ok=True)

    # ── tasks ───────────────────────────────────────────────────────────
    async def start(self, bot: Client, draft_id: int, chat_id: int, status_id: int,
                    make_names=None) -> Task | None:
        """Freeze a draft into a task. None = expired or files already taken."""
        draft = self.drafts.pop(draft_id, None)  # pop first: blocks a double tap
        if draft is None:
            return None
        settings = with_rename(await db.get(self.user_id), draft)  # fixed for the whole task
        thumb = None
        if draft.thumb_mode == "custom":
            thumb = thumb_path(self.user_id, draft.id)
        elif draft.thumb_mode != "none" and settings["thumb"]["enabled"] and settings["thumb"]["set"]:
            data = await db.get_asset(self.user_id, "thumb")
            if data:
                thumb = thumb_path(self.user_id, draft.id)
                thumb.write_bytes(data)
        names = make_names(settings, draft) if make_names else total_names(settings, draft.items)

        # checked after the awaits, so two quick Starts can't claim the same files
        if not draft.reuse and self.claimed() & {m.message_id for m in draft.items}:
            if thumb:
                thumb.unlink(missing_ok=True)
            return None
        task = Task(draft.id, tuple(draft.items), names, draft.dest, draft.dest_title,
                    settings, thumb, chat_id, status_id,
                    sticker=draft.sticker, sticker_every=draft.sticker_every,
                    user_id=self.user_id)
        _plan_stickers(task, draft)
        queued = self.busy
        self.tasks[task.id] = task
        if queued:
            await self._status(bot, task, "⏳ Queued")
        scheduler.bot = bot
        scheduler.order.append(task)
        self._wake()
        return task

    async def _hold(self) -> None:
        """/leech stays blocked while tasks run (and tasks wait for a running /leech)."""
        lock = sessions.get(self.user_id).lock
        await lock.acquire()
        if any(not t.paused for t in self.tasks.values()):
            self.ready = True
            scheduler.schedule()
        else:
            lock.release()

    def _wake(self) -> None:
        if self.ready:
            scheduler.schedule()
        elif self._holder is None or self._holder.done():
            self._holder = asyncio.create_task(self._hold())

    def _sync_lock(self) -> None:
        """With nothing left but paused tasks, /leech may run again."""
        if self.ready and all(t.paused and not t.running for t in self.tasks.values()):
            self.ready = False
            sessions.get(self.user_id).lock.release()

    async def set_paused(self, bot: Client, task_id: int, paused: bool) -> Task | None:
        """A file already being processed is always finished first."""
        task = self.tasks.get(task_id)
        if task is None or task.paused == paused:
            return task
        task.paused = paused
        if paused:
            self._sync_lock()
            scheduler.schedule()  # room / priority may go to someone else
        else:
            self._wake()
        if not task.running:
            await self._status(bot, task, "⏸ Paused - resume in /status" if paused else "⏳ Queued")
        return task

    def set_priority(self, task_id: int) -> bool | None:
        """Toggle "finish first" (one per user). None = no such task."""
        task = self.tasks.get(task_id)
        if task is None:
            return None
        value = not task.priority
        for other in self.tasks.values():
            other.priority = False
        task.priority = value
        scheduler.schedule()
        return value

    async def cancel(self, bot: Client, task_id: int) -> bool:
        task = self.tasks.get(task_id)
        if task is None:
            return False
        task.cancel.set()
        if not task.running:  # waiting: close it now
            await self._finish(bot, task)
        return True

    async def _safe_step(self, bot: Client, task: Task) -> None:
        """One unexpected error fails that file only, never the whole task."""
        before = task.index
        try:
            await self._step(bot, task)
        except Exception as e:
            log.exception("task %s: file %s failed unexpectedly", task.id, before + 1)
            if task.index == before:
                task.failed.append((task.items[before].name, f"{type(e).__name__}: {e}"[:150]))
                task.index += 1

    async def _step(self, bot: Client, task: Task) -> None:
        """Download -> process -> upload -> delete temp files, for one file."""
        media = task.items[task.index]
        res = await run_one(
            bot, sessions.get(self.user_id), media, chat_id=task.chat_id,
            status_id=task.status_id, files_left=f"{task.index + 1}/{len(task.items)}",
            markup=task_kb(task.id), new_name=task.names.get(media.message_id, ""),
            settings=task.settings, dest=task.dest, thumb_file=task.thumb, cancel=task.cancel,
            reserved=True)
        task.index += 1
        task.seconds += res.seconds
        if res.ok:
            task.done += 1
            task.uploaded.append(media.message_id)
        elif res.cancelled:
            task.cancel.set()
        else:
            task.failed.append((media.name, res.error))
        await self._sticker(bot, task, res.ok)

    async def _sticker(self, bot: Client, task: Task, uploaded: bool) -> None:
        """After a file: 1st sticker (per episode / N files), then 2nd (season / end)."""
        if task.cancel.is_set():
            return
        task.group_uploads += uploaded
        task.group2_uploads += uploaded
        if task.index in task.ends1 and task.group_uploads:
            task.group_uploads = 0
            await self._send_sticker(bot, task, task.sticker)
        if task.index in task.ends2 and task.group2_uploads:
            task.group2_uploads = 0
            await self._send_sticker(bot, task, task.sticker2)
            if task.sticker3:
                await self._send_sticker(bot, task, task.sticker3)

    async def _send_sticker(self, bot: Client, task: Task, sticker: str) -> None:
        chat = task.target
        for attempt in (1, 2):
            try:
                await bot.send_sticker(chat, sticker)
                return
            except FloodWait as e:
                if attempt == 1 and e.value <= 90:
                    await asyncio.sleep(e.value + 1)
                    continue
                task.sticker_error = f"flood wait {e.value}s"
            except Exception as e:  # a sticker must never fail the task
                task.sticker_error = str(e)[:80]
            log.warning("sticker not sent: %s", task.sticker_error)
            return

    async def _extra_post(self, bot: Client, task: Task) -> str:
        """A random saved post, last of all. Returns a note for the summary."""
        posts = task.settings.get("extra_posts")
        if not task.extra or not posts or not task.uploaded or task.cancel.is_set():
            return ""
        try:
            await saved_post.send(bot, task.target, random.choice(posts))
            return "Extra post sent"
        except Exception as e:
            log.warning("extra post failed: %s", e)
            return f"Extra post failed: {str(e)[:80]}"

    async def _status(self, bot: Client, task: Task, label: str) -> None:
        text = tl("<b>{label}</b>\n\n<b>Channel:</b> {ch}\n<b>Done:</b> {i}/{n}",
                  label=label, ch=task.dest_title, i=task.index, n=len(task.items))
        try:
            await bot.edit_message_text(task.chat_id, task.status_id, text,
                                        reply_markup=task_kb(task.id))
        except Exception as e:  # cosmetic only: network errors must not stop a task
            log.warning("status edit failed: %s", e)

    async def _delete_sources(self, bot: Client, task: Task) -> int:
        """Only files that were uploaded, and no other task still needs."""
        if not task.settings.get("autodelete", True):
            return 0
        needed = self.claimed()
        ids = [i for i in task.uploaded if i not in needed]
        session, removed = sessions.get(self.user_id), 0
        for start in range(0, len(ids), 100):
            chunk = ids[start:start + 100]
            try:
                await bot.delete_messages(task.chat_id, chunk)
            except Exception as e:
                log.warning("could not delete source files: %s", e)
                continue
            removed += len(chunk)
            for i in chunk:  # a deleted message can't be replied to any more
                session.buffer.pop(i, None)
                session.set_of.pop(i, None)
        return removed

    async def _finish(self, bot: Client, task: Task) -> None:
        if self.tasks.pop(task.id, None) is None:
            return
        if task in scheduler.order:
            scheduler.order.remove(task)
        # the files stay remembered, so they can be processed again (/clear forgets them)
        if task.thumb:
            task.thumb.unlink(missing_ok=True)
        text = tl("<b>{title}</b>\n\n<b>Channel:</b> {ch}\n<b>Uploaded:</b> {ok}/{n}\n"
                  "<b>Failed:</b> {bad}\n<b>Time:</b> {time}",
                  title="🚫 Task Cancelled" if task.cancel.is_set() else "✅ Task Completed",
                  ch=task.dest_title, ok=task.done, n=len(task.items),
                  bad=len(task.failed), time=human_time(task.seconds))
        for name, err in task.failed[:10]:
            text += "\n" + tl("❌ <code>{n}</code>: {e}", n=name[:40], e=err[:80])
        removed = 0 if task.cancel.is_set() else await self._delete_sources(bot, task)
        if removed:
            text += "\n" + tl("<b>Removed from chat:</b> {n} source files", n=removed)
        if task.sticker_error:
            text += "\n" + tl("⚠️ A sticker could not be sent: {e}", e=task.sticker_error)
        note = await self._extra_post(bot, task)
        if note:
            text += "\n" + tl("📮 {n}", n=note)
        task.sticker = task.sticker2 = task.sticker3 = ""  # nothing about the stickers is kept
        with suppress(Exception):
            await bot.edit_message_text(task.chat_id, task.status_id, text)
        self._sync_lock()
        scheduler.schedule()  # a removed task may have been holding others back
        await sweep(bot)


_queues: dict[int, UserQueue] = {}


def queue_of(user_id: int) -> UserQueue:
    if user_id not in _queues:
        _queues[user_id] = UserQueue(user_id)
    return _queues[user_id]
