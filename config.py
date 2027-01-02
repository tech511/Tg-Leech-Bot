"""Central configuration. Every secret/value comes from the environment (.env)."""
import os
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
MB = 1024 * 1024


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def _int(name: str, default: int = 0) -> int:
    try:
        return int(_env(name) or default)
    except ValueError:
        return default


def _text(name: str, default: str) -> str:
    return (os.getenv(name) or default).replace("\\n", "\n")


# ── Core ────────────────────────────────────────────────────────────────
BOT_TOKEN = _env("BOT_TOKEN")
OWNER_ID = _int("OWNER_ID")
# Future multi-user upgrade: just add ids here (comma separated) or change AccessMiddleware.
ALLOWED_USERS = {OWNER_ID} | {
    int(x) for x in _env("ALLOWED_USERS").replace(" ", "").split(",") if x.isdigit()
}
ALLOWED_USERS.discard(0)

# ── Database ────────────────────────────────────────────────────────────
DATABASE_URL = _env("DATABASE_URL")
DATABASE_NAME = _env("DATABASE_NAME", "LeechBot")
DATABASE_PAGE_NAME = _env("DATABASE_PAGE_NAME", "setting_info")  # collection name

# ── Telegram (MTProto via Pyrogram/Kurigram) ─────────────────────────────
API_ID = _int("API_ID")
API_HASH = _env("API_HASH")
WORKERS = _int("WORKERS", 16)
PORT = _int("PORT", 8080)  # health-check web server (Render sets PORT itself)

# ── Texts & images (can be a URL, a file_id or a local path) ────────────
START_CAPTION = _text(
    "START_CAPTION",
    "<b>👋 Hey {name}!</b>\n\nI'm your private leech bot.\n"
    "Send me files, then reply to one with /leech, or to the first one with /batch.\n\n"
    "Use /settings to customise thumbnail, rename, prefix, metadata and watermark.",
)
START_IMAGE = _env("START_IMAGE")
HELP_CAPTION = _text(
    "HELP_CAPTION",
    "<b>📖 Help</b>\n\n1. Send or forward your files.\n"
    "2. Reply to a file with /leech to process one file.\n"
    "3. Reply to the first file with /batch to process many files in order.\n"
    "4. Use /settings to change how files are customised.\n\n"
    "Placeholders for rename: <code>{Season Episode}</code> <code>{quality}</code> <code>{name}</code>",
)
HELP_IMAGE = _env("HELP_IMAGE")
ABOUT_CAPTION = _text(
    "ABOUT_CAPTION",
    "<b>ℹ️ About</b>\n\nA private file customisation and leech bot.\n"
    "Built with Aiogram 3, FFmpeg, Pillow and MongoDB.",
)
ABOUT_IMAGE = _env("ABOUT_IMAGE")
SETTING_IMAGE = _env("SETTING_IMAGE")
UPDATE_CHANNEL_URL = _env("UPDATE_CHANNEL_URL")

# ── Limits & performance ────────────────────────────────────────────────
MAX_FILE_SIZE = _int("MAX_FILE_SIZE_MB", 2000) * MB  # download
UPLOAD_LIMIT = _int("UPLOAD_LIMIT_MB", 2000) * MB  # Telegram cap (bots: 2 GB)
MAX_BATCH_FILES = _int("MAX_BATCH_FILES", 500)
# Tasks run side by side while their current files add up to no more than this.
# Where "today" starts for /data, in hours from UTC (5.5 = India)
UTC_OFFSET = float(_env("UTC_OFFSET") or 5.5)
PARALLEL_LIMIT_MB = _int("PARALLEL_LIMIT_MB", 450)
MAX_PARALLEL = max(1, _int("MAX_PARALLEL", 4))  # never more files than this at once
BUFFER_LIMIT = 1000 # remembered media messages per user
# Always absolute: FFmpeg runs inside the temp folder, so a relative path would break.
# A relative value such as TEMP_DIR=temp is taken from the project folder.
TEMP_DIR = (BASE_DIR / (_env("TEMP_DIR") or "temp")).resolve()
CHUNK_SIZE = 1 * MB
THUMB_MAX_PX = _int("THUMB_MAX_PX", 320)   # Telegram's documented thumbnail limit
THUMB_MAX_KB = _int("THUMB_MAX_KB", 200)
PROGRESS_INTERVAL = float(_env("PROGRESS_INTERVAL") or 4)  # seconds between edits
GET_FILE_TIMEOUT = 3600  # local server downloads inside getFile
UPLOAD_TIMEOUT = 7200

# ── FFmpeg ──────────────────────────────────────────────────────────────
FFMPEG_PRESET = _env("FFMPEG_PRESET", "ultrafast")
FFMPEG_CRF = _env("FFMPEG_CRF", "26")
FFMPEG_THREADS = _int("FFMPEG_THREADS", 0)  # 0 = use all cores
FFMPEG_TIMEOUT = _int("FFMPEG_TIMEOUT", 7200)
WM_MAX_HEIGHT = _int("WM_MAX_HEIGHT", 0)  # 0 = keep resolution; e.g. 480 = much faster watermark encode
MAX_FFMPEG_JOBS = _int("MAX_FFMPEG_JOBS", 1)

# ── Fonts for text watermark ────────────────────────────────────────────
FONT_DIR = BASE_DIR / "assets" / "fonts"


@lru_cache(maxsize=1)
def available_fonts() -> dict[str, str]:
    """name -> path. Drop .ttf/.otf files into assets/fonts to add choices."""
    fonts = {p.stem: str(p) for p in sorted(FONT_DIR.glob("*.[to]tf"))}
    if not fonts:
        for root in (Path("/usr/share/fonts"), Path("/data/data/com.termux/files/usr/share/fonts")):
            if root.exists():
                for p in sorted(root.rglob("DejaVu*.ttf")):
                    fonts.setdefault(p.stem, str(p))
    return dict(list(fonts.items())[:12])
