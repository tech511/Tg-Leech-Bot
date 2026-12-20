"""Owner-only filters + per-user input-state filters (Pyrogram)."""
from pyrogram import filters

import config
from helper.session import sessions

# Add ids to ALLOWED_USERS in .env to open the bot to more people later.
OWNER = filters.user(list(config.ALLOWED_USERS))


def in_state(name: str):
    async def check(_, __, m) -> bool:
        if not m.from_user:
            return False
        fsm = sessions.get(m.from_user.id).fsm
        if m.text and m.text.startswith("/"):  # a command cancels pending input
            await fsm.clear()
            return False
        return fsm.name == name
    return filters.create(check, f"State_{name}")


async def _any(_, __, m) -> bool:
    if not m.from_user:
        return False
    fsm = sessions.get(m.from_user.id).fsm
    if m.text and m.text.startswith("/"):
        await fsm.clear()
        return False
    return fsm.name is not None


async def _none(_, __, m) -> bool:
    return bool(m.from_user) and sessions.get(m.from_user.id).fsm.name is None


any_state = filters.create(_any, "AnyState")
NO_STATE = filters.create(_none, "NoState")
