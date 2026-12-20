"""Normalises Telegram media messages into a small MediaInfo record."""
import mimetypes
from dataclasses import dataclass

VIDEO_EXT = {".mp4", ".mkv", ".webm", ".avi", ".mov", ".m4v", ".ts", ".flv", ".wmv", ".3gp"}
AUDIO_EXT = {".mp3", ".m4a", ".flac", ".ogg", ".opus", ".wav", ".aac"}


@dataclass
class MediaInfo:
    message_id: int
    file_id: str
    unique_id: str
    name: str
    size: int
    kind: str  # video | audio | document
    mime: str = ""
    duration: int = 0
    width: int = 0
    height: int = 0
    caption: str = ""


def extract_media(msg) -> MediaInfo | None:
    if msg.video:
        obj, kind, fallback = msg.video, "video", ".mp4"
    elif msg.animation:
        obj, kind, fallback = msg.animation, "video", ".mp4"
    elif msg.audio:
        obj, kind, fallback = msg.audio, "audio", ".mp3"
    elif msg.document:
        obj, kind, fallback = msg.document, "document", ".bin"
    else:
        return None

    mime = getattr(obj, "mime_type", None) or ""
    name = getattr(obj, "file_name", None)
    if not name:
        ext = mimetypes.guess_extension(mime) or fallback
        if kind == "audio" and (obj.performer or obj.title):
            name = f"{obj.performer or ''} - {obj.title or ''}".strip(" -") + ext
        else:
            name = f"{kind}_{obj.file_unique_id}{ext}"

    return MediaInfo(
        message_id=msg.id,
        file_id=obj.file_id,
        unique_id=obj.file_unique_id,
        name=name,
        size=obj.file_size or 0,
        kind=kind,
        mime=mime,
        duration=int(getattr(obj, "duration", 0) or 0),
        width=getattr(obj, "width", 0) or 0,
        height=getattr(obj, "height", 0) or 0,
        caption=msg.caption or "",
    )
