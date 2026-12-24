
"""Entry point (Pyrogram / Kurigram, MTProto).
Handlers load from the handler/ package.
"""

import asyncio
import logging
import shutil
import time
import threading
import os
from contextlib import suppress

import pyrogram
from flask import Flask, jsonify

from pyrogram import Client, idle
from pyrogram.enums import ParseMode
from pyrogram.types import BotCommand, BotCommandScopeChat

import config
from database.setting_info import db
from handler.admin_info import load_admins
from helper.cleanup import sweep


# Logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)

logging.getLogger("pyrogram").setLevel(logging.WARNING)

log = logging.getLogger("leechbot")

STARTED = time.monotonic()


# Flask health-check website
web_app = Flask(__name__)


def start_health_server(bot: Client):

    @web_app.route("/", methods=["GET"])
    def home():
        return """
        <!DOCTYPE html>
        <html>
        <head>
            <title>TG Leech Bot</title>
            <meta name="viewport" content="width=device-width, initial-scale=1">
            <style>
                body {
                    background: #101827;
                    color: white;
                    font-family: Arial, sans-serif;
                    text-align: center;
                    padding: 70px 15px;
                }
                .card {
                    background: #1e293b;
                    padding: 30px;
                    border-radius: 15px;
                    max-width: 400px;
                    margin: auto;
                }
                .status {
                    color: #22c55e;
                    font-weight: bold;
                }
                a {
                    color: #38bdf8;
                    text-decoration: none;
                }
            </style>
        </head>
        <body>
            <div class="card">
                <h2>TG Leech Bot</h2>
                <p>Health Monitoring Dashboard</p>
                <h3 class="status">Website Online</h3>
                <p>Bot Status: <span id="bot-status">Checking...</span></p>
                <p>Uptime: <span id="uptime">Checking...</span></p>
                <a href="/health">Health API</a>
            </div>

            <script>
                async function updateStatus() {
                    try {
                        const response = await fetch('/health');
                        const data = await response.json();

                        document.getElementById('bot-status').textContent =
                            data.bot_connected ? 'Online' : 'Offline';

                        document.getElementById('uptime').textContent =
                            Math.floor(data.uptime_seconds / 60) + ' minutes';
                    } catch (error) {
                        document.getElementById('bot-status').textContent =
                            'Unavailable';
                    }
                }

                updateStatus();
                setInterval(updateStatus, 10000);
            </script>
        </body>
        </html>
        """, 200

    @web_app.route("/health", methods=["GET"])
    @web_app.route("/ping", methods=["GET"])
    def health():

        if bot.is_connected:
            return jsonify({
                "status": "ok",
                "bot_connected": True,
                "uptime_seconds": int(time.monotonic() - STARTED)
            }), 200

        return jsonify({
            "status": "error",
            "bot_connected": False
        }), 503

    port = int(os.environ.get("PORT", config.PORT))

    def run_server():
        web_app.run(
            host="0.0.0.0",
            port=port,
            threaded=True,
            use_reloader=False
        )

    thread = threading.Thread(
        target=run_server,
        daemon=True,
        name="flask-health-server"
    )

    thread.start()

    log.info("Flask health check listening on port %s", port)

    return thread


# Main application
async def main() -> None:

    if not (
        config.API_ID
        and config.API_HASH
        and config.BOT_TOKEN
        and config.OWNER_ID
    ):
        raise SystemExit(
            "API_ID, API_HASH, BOT_TOKEN and OWNER_ID must be set in .env"
        )

    # Clear crash leftovers
    shutil.rmtree(config.TEMP_DIR, ignore_errors=True)
    config.TEMP_DIR.mkdir(parents=True, exist_ok=True)

    await db.connect()

    try:
        log.info("Loaded %s added admins", await load_admins())

        if pyrogram.__version__.startswith("2.0."):
            log.warning(
                "Old Pyrogram %s found: quotes will be lost. "
                "Run: pip uninstall -y pyrogram pyrofork "
                "&& pip install --force-reinstall -r requirements.txt",
                pyrogram.__version__
            )

        # Initialize Telegram client
        app = Client(
            "leechbot",
            api_id=config.API_ID,
            api_hash=config.API_HASH,
            bot_token=config.BOT_TOKEN,
            workdir=str(config.BASE_DIR),
            plugins=dict(root="handler"),
            workers=config.WORKERS,
            parse_mode=ParseMode.HTML,

            # Allow concurrent Telegram transmissions
            max_concurrent_transmissions=4,
        )

        app_started = False

        try:
            # Start Flask before connecting Telegram
            health_thread = start_health_server(app)

            # Start Telegram bot
            await app.start()
            app_started = True

            commands = [
                BotCommand("start", "Start the bot"),
                BotCommand("settings", "Customisation settings"),
                BotCommand("leech", "Reply to a file to process it"),
                BotCommand("batch", "Reply to the first file to process many"),
                BotCommand("custom_leech", "Batch with season/episode sequence"),
                BotCommand("target_channel", "Add or delete upload channels"),
                BotCommand("status", "Progress of all tasks"),
                BotCommand("main_channel", "Add or delete main channels"),
                BotCommand("post", "Reply to a photo to create a post"),
            ]

            await app.set_bot_commands(commands)

            # Owner-only admin commands
            with suppress(Exception):
                await app.set_bot_commands(
                    commands + [
                        BotCommand("add_admin", "Give a user access"),
                        BotCommand("del_admin", "Remove a user's access"),
                    ],
                    scope=BotCommandScopeChat(
                        chat_id=config.OWNER_ID
                    )
                )

            # Cleanup previous tasks
            await sweep(app)

            log.info("Bot started successfully")

            # Keep bot running
            await idle()

        finally:
            log.info("Shutting down bot...")

            if app_started:
                await app.stop()

            shutil.rmtree(
                config.TEMP_DIR,
                ignore_errors=True
            )

    finally:
        await db.close()
        log.info("Database connection closed")


if __name__ == "__main__":
    asyncio.run(main())
