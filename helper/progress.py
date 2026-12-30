"""Live progress panel: stage trail, bar, %, size, smoothed speed, ETA, elapsed, files.
Edits one or more messages (DM status + optional target channel) every few seconds."""
import asyncio
import logging
import time

from pyrogram import Client
from pyrogram.errors import FloodWait, MessageNotModified

import config
from helper import usage
from helper.session import Cancelled
from helper.ui import tiny, tl

log = logging.getLogger(__name__)
ICON = {"Downloading": "⬇️", "Processing": "⚙️", "Uploading": "⬆️"}


def human_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.2f} {unit}"
        n /= 1024
    return ""


def human_time(sec: float) -> str:
    sec = int(max(sec, 0))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}h {m}m {s}s" if h else (f"{m}m {s}s" if m else f"{s}s")


def bar(pct: float, width: int = 15) -> str:
    filled = int(width * pct / 100)
    return "█" * filled + "░" * (width - filled)


class Progress:
    def __init__(self, bot: Client, targets: list[tuple[int, int]], name: str = "",
                 cancel: asyncio.Event | None = None, markup=None, files_left: str = "") -> None:
        self.bot, self.targets, self.name = bot, targets, name
        self.cancel, self.markup, self.files_left = cancel, markup, files_left
        self.user_id = 0  # set to count the bytes for /data
        self._stage: str | None = None
        self._trail: list[str] = []
        self._t0 = self._last = self._last_t = 0.0
        self._last_done = 0.0
        self._ema = 0.0  # smoothed speed (bytes/s or units/s)
        self.interval = config.PROGRESS_INTERVAL  # grows automatically after a flood wait
        self._pending: str | None = None
        self._task: asyncio.Task | None = None

    def reset(self) -> None:
        """Start the current stage again (used when a download is retried)."""
        self._stage = None

    async def update(self, done: float, total: float, stage: str,
                     as_bytes: bool = True, force: bool = False) -> None:
        if self.cancel is not None and self.cancel.is_set():
            raise Cancelled()
        now = time.monotonic()
        if stage != self._stage:  # new stage: reset the speed tracking
            self._stage, self._t0, self._last_t, self._last_done, self._ema = stage, now, now, done, 0.0
            if stage not in self._trail:
                self._trail.append(stage)
            force = True
        elif now - self._last_t >= 0.5:  # smooth the speed so ETA does not jump around
            inst = (done - self._last_done) / (now - self._last_t)
            self._ema = inst if not self._ema else 0.3 * inst + 0.7 * self._ema
            self._last_t, self._last_done = now, done

        if not force and now - self._last < self.interval:
            return
        self._last = now

        elapsed = now - self._t0
        speed = self._ema or (done / elapsed if elapsed > 0 else 0)
        pct = min(100.0, done * 100 / total) if total else 0.0
        eta = (total - done) / speed if speed > 0 and total > done else 0

        lines = ["{icon} <b>{stage}</b>"]
        if len(self._trail) > 1:
            lines.append("{trail}")
        lines += ["", "<code>[{bar}] {pct}%</code>", "", "<blockquote>"]
        vals = dict(icon=ICON.get(stage, "📡"), stage=tiny(stage), bar=bar(pct), pct=f"{pct:.1f}",
                    trail=" → ".join(f"{'▶️' if s == stage else '✅'} {tiny(s)}" for s in self._trail))
        if as_bytes:
            lines += ["<b>Size:</b> {done} / {total}", "<b>Speed:</b> {speed}/s"]
            vals.update(done=human_size(done), total=human_size(total) if total else "?",
                        speed=human_size(speed))
        lines += ["<b>ETA:</b> {eta}", "<b>Elapsed:</b> {elapsed}"]
        vals.update(eta=human_time(eta) if (total and speed) else "calculating…",
                    elapsed=human_time(elapsed))
        if self.files_left:
            lines.append("<b>Files:</b> {files}")
            vals["files"] = self.files_left
        lines.append("</blockquote>")
        await self._push(tl("\n".join(lines), **vals))

    def callback(self, client: Client, stage: str, total_hint: int = 0):
        """Pyrogram progress callback. total_hint is used when Pyrogram reports total=0
        (it does for downloads started from a bare file_id)."""
        seen = 0  # one callback per attempt, so retries are counted too

        async def cb(current: int, total: int) -> None:
            nonlocal seen
            limit = total or total_hint
            done = min(current, limit) if limit else current
            if self.user_id and done > seen:
                key = "down" if stage == "Downloading" else "up"
                usage.add(self.user_id, **{key: done - seen})
                seen = done
            if self.cancel is not None and self.cancel.is_set():
                client.stop_transmission()
            await self.update(current, total or total_hint, stage)
        return cb

    async def _push(self, text: str) -> None:
        """Never blocks the transfer: the newest text is sent by a background task."""
        self._pending = text
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._flush())

    async def _flush(self) -> None:
        while self._pending is not None:
            text, self._pending = self._pending, None
            await asyncio.gather(*(self._edit(i, c, m, text)
                                   for i, (c, m) in enumerate(self.targets)))

    async def _edit(self, i: int, chat_id: int, msg_id: int, text: str) -> None:
        try:
            await self.bot.edit_message_text(
                chat_id, msg_id, text, reply_markup=self.markup if i == 0 else None)
        except FloodWait as e:
            self.interval = min(self.interval + 2, 15)  # edit less often from now on
            self._last = time.monotonic() + e.value
        except MessageNotModified:
            pass
        except Exception as e:  # never let a progress edit kill a transfer
            log.warning("progress edit failed: %s", e)

    async def close(self) -> None:
        """Drop queued edits so a stale progress text can't overwrite the final message."""
        self._pending = None
        task = self._task
        if task is not None and not task.done():
            await asyncio.wait({task}, timeout=3)
            if not task.done():
                task.cancel()
