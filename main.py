"""Entry point (Pyrogram / Kurigram, MTProto). Handlers load from the handler/ package."""
import asyncio
import logging
import shutil

from pyrogram import Client, idle
from pyrogram.enums import ParseMode
from pyrogram.types import BotCommand

import config
from database.setting_info import db

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("pyrogram").setLevel(logging.WARNING)
log = logging.getLogger("leechbot")


async def main() -> None:
    if not (config.API_ID and config.API_HASH and config.BOT_TOKEN and config.OWNER_ID):
        raise SystemExit("API_ID, API_HASH, BOT_TOKEN and OWNER_ID must be set in .env")

    shutil.rmtree(config.TEMP_DIR, ignore_errors=True)  # clear crash leftovers
    config.TEMP_DIR.mkdir(parents=True, exist_ok=True)
    await db.connect()

    app = Client(
        "leechbot", api_id=config.API_ID, api_hash=config.API_HASH, bot_token=config.BOT_TOKEN,
        workdir=str(config.BASE_DIR), plugins=dict(root="handler"),
        workers=config.WORKERS, parse_mode=ParseMode.HTML,
    )
    await app.start()
    await app.set_bot_commands([
        BotCommand("start", "Start the bot"),
        BotCommand("settings", "Customisation settings"),
        BotCommand("leech", "Reply to a file to process it"),
        BotCommand("batch", "Reply to the first file to process many"),
    ])
    log.info("Bot started")
    try:
        await idle()
    finally:
        await app.stop()
        await db.close()
        shutil.rmtree(config.TEMP_DIR, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(main())
