
"""Entry point (Pyrogram / Kurigram, MTProto). Handlers load from the handler/ package."""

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
from helper import usage
from helper.cleanup import sweep


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)
logging.getLogger("pyrogram").setLevel(logging.WARNING)
logging.getLogger("werkzeug").setLevel(logging.WARNING)

log = logging.getLogger("leechbot")
STARTED = time.monotonic()

web_app = Flask(__name__)
bot_instance = None


# ---------------- Flask Health Dashboard ----------------

@web_app.route("/", methods=["GET"])
def home():
    return """
    <!DOCTYPE html>
    <html>
    <head>
        <title>Leech Bot Monitor</title>
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <style>
            body {
                background: #101827;
                color: white;
                font-family: Arial, sans-serif;
                display: flex;
                justify-content: center;
                align-items: center;
                min-height: 100vh;
                margin: 0;
            }
            .card {
                background: #1e293b;
                padding: 30px;
                border-radius: 15px;
                text-align: center;
                width: 85%;
                max-width: 400px;
            }
            h2 { color: #38bdf8; }
            #status {
                font-size: 20px;
                margin: 20px 0;
            }
            .small {
                color: #94a3b8;
                font-size: 13px;
            }
        </style>
    </head>
    <body>
        <div class="card">
            <h2>Leech Bot Monitor</h2>
            <div id="status">Checking status...</div>
            <p class="small" id="uptime">Please wait...</p>
        </div>

        <script>
            async function updateStatus() {
                try {
                    const response = await fetch('/health');
                    const data = await response.json();

                    document.getElementById('status').innerText =
                        data.bot_connected ? '🟢 Bot Online' : '🔴 Bot Offline';

                    document.getElementById('uptime').innerText =
                        'Uptime: ' + data.uptime_seconds + ' seconds';
                } catch (error) {
                    document.getElementById('status').innerText =
                        '🔴 Server Unavailable';
                }
            }

            updateStatus();
            setInterval(updateStatus, 10000);
        </script>
    </body>
    </html>
    """


@web_app.route("/health", methods=["GET", "HEAD"])
@web_app.route("/ping", methods=["GET", "HEAD"])
def health_check():

    connected = (
        bot_instance is not None
        and bot_instance.is_connected
    )

    uptime = int(time.monotonic() - STARTED)

    response = {
        "status": "ok" if connected else "offline",
        "bot_connected": connected,
        "uptime_seconds": uptime
    }

    return jsonify(response), 200 if connected else 503


def start_health_server(app: Client):

    global bot_instance
    bot_instance = app

    def run_server():
        port = int(os.environ.get("PORT", config.PORT))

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

    log.info(
        "Flask health server starting on port %s",
        os.environ.get("PORT", config.PORT)
    )


# ---------------- Main Bot ----------------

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

    # Clear temporary files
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

        app = Client(
            "leechbot",
            api_id=config.API_ID,
            api_hash=config.API_HASH,
            bot_token=config.BOT_TOKEN,
            workdir=str(config.BASE_DIR),
            plugins=dict(root="handler"),
            workers=config.WORKERS,
            parse_mode=ParseMode.HTML,

            # Parallel transmission support
            max_concurrent_transmissions=config.MAX_PARALLEL + 2,
        )

        # Start Flask before connecting Telegram
        start_health_server(app)

        app_started = False

        try:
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
                BotCommand("clear", "Forget the remembered files"),
                BotCommand("autodelete", "Turn source file deletion on/off"),
                BotCommand("data", "Data usage"),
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
                    scope=BotCommandScopeChat(chat_id=config.OWNER_ID)
                )

            await sweep(app)

            log.info("Bot started")

            await idle()

        finally:
            if app_started:
                await app.stop()

            # Flush usage data before closing the database
            await usage.flush()

    finally:
        await db.close()
        shutil.rmtree(config.TEMP_DIR, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(main())
