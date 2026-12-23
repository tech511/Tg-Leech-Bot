"""Entry point (Pyrogram / Kurigram, MTProto). Handlers load from the handler/ package."""
import asyncio
import logging
import shutil
import time
from contextlib import suppress

import pyrogram
from pyrogram import Client, idle
from pyrogram.enums import ParseMode
from pyrogram.types import BotCommand, BotCommandScopeChat

import config
from database.setting_info import db
from handler.admin_info import load_admins
from helper.cleanup import sweep

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("pyrogram").setLevel(logging.WARNING)
log = logging.getLogger("leechbot")
STARTED = time.monotonic()


async def start_health_server(app: Client) -> asyncio.AbstractServer:
    """Tiny dependency-free HTTP server for UptimeRobot / Render health checks.
    GET or HEAD on /, /health or /ping -> 200 while the bot is connected, 503 otherwise."""
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            line = await asyncio.wait_for(reader.readline(), 5)
            parts = line.decode(errors="ignore").split()
            method = parts[0] if parts else ""
            path = parts[1].split("?")[0] if len(parts) > 1 else "/"
            while (await asyncio.wait_for(reader.readline(), 5)) not in (b"\r\n", b"\n", b""):
                pass  # drain request headers
            if method not in ("GET", "HEAD") or path not in ("/", "/health", "/ping"):
                status, body = "404 Not Found", b'{"status":"not found"}'
            elif app.is_connected:
                status = "200 OK"
                body = ('{"status":"ok","uptime_seconds":%d}' % (time.monotonic() - STARTED)).encode()
            else:
                status, body = "503 Service Unavailable", b'{"status":"bot disconnected"}'
            head = (f"HTTP/1.1 {status}\r\nContent-Type: application/json\r\n"
                    f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n")
            writer.write(head.encode() + (b"" if method == "HEAD" else body))
            await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(handle, "0.0.0.0", config.PORT)
    log.info("Health check listening on port %s", config.PORT)
    return server


async def main() -> None:
    if not (config.API_ID and config.API_HASH and config.BOT_TOKEN and config.OWNER_ID):
        raise SystemExit("API_ID, API_HASH, BOT_TOKEN and OWNER_ID must be set in .env")

    shutil.rmtree(config.TEMP_DIR, ignore_errors=True)  # clear crash leftovers
    config.TEMP_DIR.mkdir(parents=True, exist_ok=True)
    await db.connect()
    log.info("Loaded %s added admins", await load_admins())
    if pyrogram.__version__.startswith("2.0."):
        log.warning("Old Pyrogram %s found: quotes will be lost. Run: pip uninstall -y pyrogram pyrofork "
                    "&& pip install --force-reinstall -r requirements.txt", pyrogram.__version__)

    app = Client(
        "leechbot", api_id=config.API_ID, api_hash=config.API_HASH, bot_token=config.BOT_TOKEN,
        workdir=str(config.BASE_DIR), plugins=dict(root="handler"),
        workers=config.WORKERS, parse_mode=ParseMode.HTML,
    )
    health = await start_health_server(app)  # open the port first so Render sees it
    await app.start()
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
    with suppress(Exception):  # admin commands appear only in the owner's menu
        await app.set_bot_commands(commands + [
            BotCommand("add_admin", "Give a user access"),
            BotCommand("del_admin", "Remove a user's access"),
        ], scope=BotCommandScopeChat(chat_id=config.OWNER_ID))
    await sweep(app)  # progress messages left behind by a crash or restart
    log.info("Bot started")
    try:
        await idle()
    finally:
        health.close()
        await app.stop()
        await db.close()
        shutil.rmtree(config.TEMP_DIR, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(main())
