"""Live progress: bar, speed, ETA, elapsed, files left. Edits one or more messages
(the DM status message and, when set, the target channel) every few seconds."""
import asyncio
import logging
import time

from pyrogram import Client
from pyrogram.errors import FloodWait, MessageNotModified

import config
from helper.session import Cancelled
from helper.ui import tiny, tl

log = logging.getLogger(__name__)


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


def bar(pct: float, width: int = 12) -> str:
    filled = int(width * pct / 100)
    return "█" * filled + "░" * (width - filled)


class Progress:
    def __init__(self, bot: Client, targets: list[tuple[int, int]], name: str,
                 cancel: asyncio.Event | None = None, markup=None, files_left: str = "") -> None:
        self.bot, self.targets, self.name = bot, targets, name
        self.cancel, self.markup, self.files_left = cancel, markup, files_left
        self._stage: str | None = None
        self._t0 = 0.0
        self._last = 0.0

    async def update(self, done: float, total: float, stage: str,
                     as_bytes: bool = True, force: bool = False) -> None:
        if self.cancel is not None and self.cancel.is_set():
            raise Cancelled()
        now = time.monotonic()
        if stage != self._stage:
            self._stage, self._t0, force = stage, now, True
        if not force and now - self._last < config.PROGRESS_INTERVAL:
            return
        self._last = now

        pct = min(100.0, done * 100 / total) if total else 0.0
        elapsed = now - self._t0
        rate = done / elapsed if elapsed > 0 else 0
        eta = (total - done) / rate if rate > 0 and total else 0

        lines = ["<b>{stage}</b>", "", "<code>{name}</code>", "", "<code>[{bar}] {pct}%</code>"]
        vals = dict(stage=tiny(stage), name=self.name, bar=bar(pct), pct=f"{pct:.1f}")
        if as_bytes:
            lines += ["<b>Done:</b> {done} / {total}", "<b>Speed:</b> {speed}/s"]
            vals.update(done=human_size(done), total=human_size(total), speed=human_size(rate))
        lines += ["<b>ETA:</b> {eta}", "<b>Elapsed:</b> {elapsed}"]
        vals.update(eta=human_time(eta), elapsed=human_time(elapsed))
        if self.files_left:
            lines.append("<b>Files:</b> {files}")
            vals["files"] = self.files_left
        await self._push(tl("\n".join(lines), **vals))

    def callback(self, client: Client, stage: str):
        """Pyrogram progress callback; cancelling stops the transfer."""
        async def cb(current: int, total: int) -> None:
            if self.cancel is not None and self.cancel.is_set():
                client.stop_transmission()
            await self.update(current, total, stage)
        return cb

    async def _push(self, text: str) -> None:
        async def one(i: int, chat_id: int, msg_id: int) -> None:
            try:
                await self.bot.edit_message_text(
                    chat_id, msg_id, text, reply_markup=self.markup if i == 0 else None)
            except FloodWait as e:
                self._last = time.monotonic() + e.value  # back off
            except MessageNotModified:
                pass
            except Exception as e:  # never let a progress edit kill a transfer
                log.debug("progress edit failed: %s", e)

        await asyncio.gather(*(one(i, c, m) for i, (c, m) in enumerate(self.targets)))
