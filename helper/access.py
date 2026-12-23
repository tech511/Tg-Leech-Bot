"""Owner-only filters + per-user input-state filters (Pyrogram)."""
from pyrogram import filters

import config
from helper.session import sessions

# Add ids to ALLOWED_USERS in .env to open the bot to more people later.
OWNER = filters.user(list(config.ALLOWED_USERS))  # live: /add_admin adds to it
OWNER_ONLY = filters.user([config.OWNER_ID])  # the real owner
NOT_OWNER_TEXT = "Only the bot owner can do this."


async def may_use_channel(bot, chat_id: int, user_id: int) -> bool:
    """The bot being admin is not enough: added users must be admins of the channel
    too, or they could post into someone else's."""
    if user_id == config.OWNER_ID:
        return True
    try:
        status = str((await bot.get_chat_member(chat_id, user_id)).status).upper()
    except Exception:
        return False
    return "ADMIN" in status or "OWNER" in status


def in_state(name: str):
    async def check(_, __, m) -> bool:
        if not m.from_user:
            return False
        if m.text and m.text.startswith("/"):  # commands are never treated as input
            return False
        return sessions.get(m.from_user.id).fsm.name == name
    return filters.create(check, f"State_{name}")


async def _any(_, __, m) -> bool:
    if not m.from_user:
        return False
    if m.text and m.text.startswith("/"):
        return False
    return sessions.get(m.from_user.id).fsm.name is not None


async def _none(_, __, m) -> bool:
    return bool(m.from_user) and sessions.get(m.from_user.id).fsm.name is None


any_state = filters.create(_any, "AnyState")
NO_STATE = filters.create(_none, "NoState")
