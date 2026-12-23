"""Per-user sessions. Each user gets an isolated lock, cancel flag, media buffer,
batch queue and temp directory - so adding more users later needs no rewrite."""
import asyncio
import shutil
from collections import OrderedDict
from pathlib import Path

import config


# One file is processed at a time, even when several users have tasks.
processing_lock = asyncio.Lock()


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
        self.batch: list = []
        self.batch_msg_id: int | None = None
        self.return_to_batch = False  # settings opened from the batch panel
        self.root: Path = config.TEMP_DIR / str(user_id)

    def remember(self, media) -> None:
        self.buffer[media.message_id] = media
        while len(self.buffer) > config.BUFFER_LIMIT:
            self.buffer.popitem(last=False)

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
