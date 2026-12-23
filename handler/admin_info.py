"""Admin storage. Admins are saved in the database and loaded again on start-up.

OWNER (helper/access.py) is a live set, so adding or removing an id here takes effect
at once in every handler. ALLOWED_USERS from .env keeps working as before."""
import config
from database.setting_info import db
from helper.access import OWNER
from helper.management import queue_of
from helper.session import sessions


def is_fixed(user_id: int) -> bool:
    """The owner and .env users can't be removed from the chat."""
    return user_id in config.ALLOWED_USERS


async def load_admins() -> int:
    admins = await db.list_admins()
    for admin in admins:
        OWNER.add(admin["_id"])
    return len(admins)


async def list_admins() -> list[dict]:
    return await db.list_admins()


async def add_admin(user_id: int, name: str) -> None:
    await db.add_admin(user_id, name)  # saved first, so a failure grants nothing
    OWNER.add(user_id)


async def remove_admin(bot, user_id: int) -> None:
    """Revoke access and stop whatever that user still has running."""
    await db.del_admin(user_id)
    if is_fixed(user_id):
        return
    OWNER.discard(user_id)
    session, queue = sessions.get(user_id), queue_of(user_id)
    await session.fsm.clear()
    session.cancel.set()  # a running /leech
    for draft_id in list(queue.drafts):
        queue.drop_draft(draft_id)
    for task_id in list(queue.tasks):
        await queue.cancel(bot, task_id)
