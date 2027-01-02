"""Per-user sessions. Each user gets an isolated lock, cancel flag, media buffer,
batch queue and temp directory - so adding more users later needs no rewrite."""
import asyncio
import shutil
from collections import OrderedDict
from pathlib import Path

import config


class SizeGate:
    """Shared by every user: how many files (and how many bytes) may be in work at once.
    A file bigger than the limit is still processed, but alone."""
    def __init__(self) -> None:
        self.used = self.running = self.waiting = 0
        self.listeners: list = []  # called whenever room is freed

    @property
    def limit(self) -> int:
        return config.PARALLEL_LIMIT_MB * config.MB

    def _cost(self, size: int) -> int:
        return size if size > 0 else self.limit  # unknown size: run it alone

    def fits(self, size: int) -> bool:
        return self.running == 0 or (self.running < config.MAX_PARALLEL
                                     and self.used + self._cost(size) <= self.limit)

    def take(self, size: int) -> int:
        cost = self._cost(size)
        self.used += cost
        self.running += 1
        return cost

    def release(self, cost: int) -> None:
        self.used -= cost
        self.running -= 1
        self._notify()

    def _notify(self) -> None:
        for listener in self.listeners:
            listener()

    async def acquire(self, size: int, cancel: asyncio.Event) -> int | None:
        """For /leech: wait for room. None if cancelled while waiting."""
        self.waiting += 1
        try:
            while not self.fits(size):
                if cancel.is_set():
                    return None
                await asyncio.sleep(0.5)
            return self.take(size)
        finally:
            self.waiting -= 1
            self._notify()


gate = SizeGate()


class Cancelled(Exception):
    """Raised when the user cancels the running task."""


class UserError(Exception):
    """An error whose message is safe to show to the user."""


class FSM:
    """Tiny per-user input state (replaces aiogram FSM)."""
    def __init__(self) -> None:
        self.name: str | None = None
        self.data: dict = {}

    async def get_data(self) -> dict:
        return dict(self.data)

    async def set_state(self, name) -> None:
        self.name = name

    async def update_data(self, **kw) -> None:
        self.data.update(kw)

    async def clear(self) -> None:
        self.name, self.data = None, {}


class Session:
    def __init__(self, user_id: int) -> None:
        self.user_id = user_id
        self.fsm = FSM()
        self.lock = asyncio.Lock()  # held while a leech/batch is running
        self.cancel = asyncio.Event()
        self.buffer: OrderedDict[int, object] = OrderedDict()  # message_id -> MediaInfo
        self.set_of: dict[int, int] = {}  # message_id -> which set it belongs to
        self._set_no = 0
        self._set_closed = True
        self.batch: list = []
        self.batch_msg_id: int | None = None
        self.return_to_batch = False  # settings opened from the batch panel
        self.root: Path = config.TEMP_DIR / str(user_id)

    def remember(self, media) -> None:
        # files keep adding to one set until a command uses them or /clear
        if media.message_id not in self.set_of:
            if self._set_closed:
                self._set_no += 1
                self._set_closed = False
            self.set_of[media.message_id] = self._set_no
        self.buffer[media.message_id] = media
        while len(self.buffer) > config.BUFFER_LIMIT:
            old, _ = self.buffer.popitem(last=False)
            self.set_of.pop(old, None)

    def current_set(self) -> list:
        """Files received since the last /batch, /custom_leech or /clear."""
        if self._set_closed:
            return []
        return [m for i, m in self.buffer.items() if self.set_of.get(i) == self._set_no]

    def close_set(self) -> None:
        """Files received from now on belong to a new set."""
        self._set_closed = True

    def forget_all(self, keep: set[int] = frozenset()) -> int:
        """Forget every file except the ids in keep. Returns how many were forgotten."""
        gone = [i for i in self.buffer if i not in keep]
        for i in gone:
            del self.buffer[i]
            self.set_of.pop(i, None)
        self._set_closed = True
        return len(gone)

    def workdir(self, tag: str) -> Path:
        path = self.root / str(tag)
        path.mkdir(parents=True, exist_ok=True)
        return path

    @staticmethod
    async def remove(path: Path) -> None:
        await asyncio.to_thread(shutil.rmtree, path, True)


class SessionManager:
    def __init__(self) -> None:
        self._sessions: dict[int, Session] = {}

    def get(self, user_id: int) -> Session:
        if user_id not in self._sessions:
            self._sessions[user_id] = Session(user_id)
        return self._sessions[user_id]


sessions = SessionManager()
