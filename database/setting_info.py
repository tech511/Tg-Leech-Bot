"""MongoDB storage. One document per user in the `setting_info` collection.

Updates only touch the changed keys ($set with dotted paths), never the whole document.
Binary assets (thumbnail, logo) live in a sibling collection so settings reads stay small.
"""
import copy
import logging

from bson import Binary
from pymongo import AsyncMongoClient

import config

log = logging.getLogger(__name__)

META_FIELDS = (
    "title", "video_title", "audio_title", "video", "audio", "subtitle", "artist", "author",
    "studio", "publisher", "channel", "source", "dubbed_by", "official_site", "website",
    "genre", "copyright", "encoded_by", "comment", "custom_tag",
)

DEFAULTS = {
    "thumb": {"enabled": False, "set": False},
    "prefix": {"enabled": False, "text": ""},
    "rename": {"enabled": False, "format": ""},
    "metadata": {
        "enabled": False, **{k: "" for k in META_FIELDS},
    },
    "watermark": {
        "enabled": False, "text": "", "font": "", "logo": False,
        "logo_shape": "off",  # off | circle | border
        "position": "br", "size": 4, "color": "white", "opacity": 70, "logo_size": 12,
    },
    "channel": {"enabled": False, "id": None, "title": ""},
    "main_channels": [],  # /main_channel: used by /post only
    "autodelete": True,  # remove uploaded source files from the chat
    "extra_posts": [],  # Settings -> Extra Post (up to 5)
    "button_sets": [],  # /post: recently used button names (never the links)
    "targets": [],  # /target_channel: [{"id": int, "title": str}]
}


def _merge(base: dict, over: dict | None) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


class SettingDB:
    def __init__(self) -> None:
        self.client = None
        self.col = None
        self.assets = None
        self.progress = None
        self.admins = None
        self.usage = None

    async def connect(self) -> None:
        if not config.DATABASE_URL:
            raise RuntimeError("DATABASE_URL is not set")
        self.client = AsyncMongoClient(config.DATABASE_URL, serverSelectionTimeoutMS=15000)
        database = self.client[config.DATABASE_NAME]
        self.col = database[config.DATABASE_PAGE_NAME]
        self.assets = database[f"{config.DATABASE_PAGE_NAME}_assets"]
        self.progress = database[f"{config.DATABASE_PAGE_NAME}_progress"]
        self.admins = database[f"{config.DATABASE_PAGE_NAME}_admins"]
        self.usage = database[f"{config.DATABASE_PAGE_NAME}_usage"]
        await self.client.admin.command("ping")
        log.info("MongoDB connected")

    async def close(self) -> None:
        if self.client is not None:
            await self.client.close()

    # ── settings ────────────────────────────────────────────────────────
    async def get(self, user_id: int) -> dict:
        return _merge(DEFAULTS, await self.col.find_one({"_id": user_id}))

    async def update(self, user_id: int, changes: dict) -> None:
        """changes uses dotted keys, e.g. {"prefix.text": "[X]", "prefix.enabled": True}."""
        await self.col.update_one({"_id": user_id}, {"$set": changes}, upsert=True)

    async def reset(self, user_id: int) -> None:
        saved = await self.get(user_id)  # channel lists survive a settings reset
        keep = {k: saved[k] for k in ("targets", "main_channels", "button_sets", "extra_posts") if saved[k]}
        await self.col.delete_one({"_id": user_id})
        if keep:
            await self.update(user_id, keep)
        await self.assets.delete_many({"_id": {"$in": [f"{user_id}:thumb", f"{user_id}:logo"]}})

    # ── binary assets ───────────────────────────────────────────────────
    async def set_asset(self, user_id: int, kind: str, data: bytes) -> None:
        key = f"{user_id}:{kind}"
        await self.assets.replace_one({"_id": key}, {"_id": key, "data": Binary(data)}, upsert=True)

    async def get_asset(self, user_id: int, kind: str) -> bytes | None:
        doc = await self.assets.find_one({"_id": f"{user_id}:{kind}"})
        return bytes(doc["data"]) if doc else None

    async def del_asset(self, user_id: int, kind: str) -> None:
        await self.assets.delete_one({"_id": f"{user_id}:{kind}"})

    # ── progress messages that still have to be deleted ─────────────────
    async def add_progress(self, chat_id: int, msg_id: int) -> None:
        key = f"{chat_id}:{msg_id}"
        await self.progress.replace_one(
            {"_id": key}, {"_id": key, "chat": chat_id, "msg": msg_id}, upsert=True)

    async def del_progress(self, chat_id: int, msg_id: int) -> None:
        await self.progress.delete_one({"_id": f"{chat_id}:{msg_id}"})

    async def list_progress(self) -> list[tuple[int, int]]:
        return [(d["chat"], d["msg"]) async for d in self.progress.find()]

    # ── admins (see handler/admin_info.py) ──────────────────────────────
    async def add_admin(self, user_id: int, name: str) -> None:
        await self.admins.replace_one(
            {"_id": user_id}, {"_id": user_id, "name": name}, upsert=True)

    async def del_admin(self, user_id: int) -> None:
        await self.admins.delete_one({"_id": user_id})

    async def list_admins(self) -> list[dict]:
        return [d async for d in self.admins.find()]

    # ── data usage (see helper/usage.py) ────────────────────────────────
    async def add_usage(self, user_id: int, day: str, down: int, up: int) -> None:
        await self.usage.update_one(
            {"_id": f"{user_id}:{day}"},
            {"$inc": {"down": down, "up": up}, "$setOnInsert": {"user": user_id, "day": day}},
            upsert=True)

    async def list_usage(self, user_id: int | None) -> list[dict]:
        """None = every user."""
        query = {} if user_id is None else {"user": user_id}
        return [d async for d in self.usage.find(query)]


db = SettingDB()
