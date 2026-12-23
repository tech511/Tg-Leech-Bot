
import asyncio
import logging
import os
import shutil
import threading

from flask import Flask
from pyrogram import Client, idle
from pyrogram.enums import ParseMode
from pyrogram.types import BotCommand

import config
from database.setting_info import db
from helper.cleanup import sweep


# Logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

logging.getLogger("pyrogram").setLevel(logging.WARNING)
log = logging.getLogger("leechbot")


# Flask health-check website
web_app = Flask(__name__)


@web_app.route("/")
def home():
    return "TG Leech Bot is running!", 200


@web_app.route("/health")
def health():
    return {
        "status": "ok",
        "message": "TG Leech Bot is running!"
    }, 200


# Pyrogram bot
async def main():

    if not (
        config.API_ID
        and config.API_HASH
        and config.BOT_TOKEN
        and config.OWNER_ID
    ):
        raise SystemExit(
            "API_ID, API_HASH, BOT_TOKEN and OWNER_ID must be set in .env"
        )

    # Clear temporary files
    shutil.rmtree(config.TEMP_DIR, ignore_errors=True)
    config.TEMP_DIR.mkdir(parents=True, exist_ok=True)

    # Initialize database
    await db.connect()

    # Initialize Telegram bot
    app = Client(
        "leechbot",
        api_id=config.API_ID,
        api_hash=config.API_HASH,
        bot_token=config.BOT_TOKEN,
        workdir=str(config.BASE_DIR),
        plugins=dict(root="handler"),
        workers=config.WORKERS,
        parse_mode=ParseMode.HTML,
    )

    app_started = False

    try:

        # Start Flask health server in background thread
        port = int(os.environ.get("PORT", config.PORT))

        web_thread = threading.Thread(
            target=lambda: web_app.run(
                host="0.0.0.0",
                port=port,
                use_reloader=False,
                threaded=True
            ),
            daemon=True,
            name="flask-health-server"
        )

        web_thread.start()

        log.info("Flask health server started on port %s", port)

        # Start Telegram bot
        await app.start()
        app_started = True

        # Register bot commands
        await app.set_bot_commands([
            BotCommand("start", "Start the bot"),
            BotCommand("settings", "Customisation settings"),
            BotCommand("leech", "Reply to a file to process it"),
            BotCommand("batch", "Reply to the first file to process many"),
            BotCommand("custom_leech", "Batch with season/episode sequence"),
            BotCommand("target_channel", "Add or delete upload channels"),
            BotCommand("status", "Progress of all tasks"),
            BotCommand("main_channel", "Add or delete main channels"),
            BotCommand("post", "Reply to a photo to create a post"),
        ])

        # Clean leftover tasks
        await sweep(app)

        log.info("TG Leech Bot started successfully")

        # Keep bot running
        await idle()

    finally:

        log.info("Shutting down TG Leech Bot...")

        if app_started:
            await app.stop()

        await db.close()

        shutil.rmtree(
            config.TEMP_DIR,
            ignore_errors=True
        )

        log.info("Bot shutdown completed")


if __name__ == "__main__":
    asyncio.run(main())
