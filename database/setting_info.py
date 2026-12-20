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

META_FIELDS = ("audio", "subtitle", "title", "artist", "author")

DEFAULTS = {
    "thumb": {"enabled": False, "set": False},
    "prefix": {"enabled": False, "text": ""},
    "rename": {"enabled": False, "format": ""},
    "metadata": {
        "enabled": False, "audio": "", "subtitle": "", "title": "",
        "artist": "", "author": "", "clear_old": False,
    },
    "watermark": {
        "enabled": False, "text": "", "font": "", "logo": False,
        "logo_shape": "off",  # off | circle | border
        "position": "br", "size": 4, "color": "white", "opacity": 70, "logo_size": 12,
    },
    "channel": {"enabled": False, "id": None, "title": ""},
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

    async def connect(self) -> None:
        if not config.DATABASE_URL:
            raise RuntimeError("DATABASE_URL is not set")
        self.client = AsyncMongoClient(config.DATABASE_URL, serverSelectionTimeoutMS=15000)
        database = self.client[config.DATABASE_NAME]
        self.col = database[config.DATABASE_PAGE_NAME]
        self.assets = database[f"{config.DATABASE_PAGE_NAME}_assets"]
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
        await self.col.delete_one({"_id": user_id})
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


db = SettingDB()
