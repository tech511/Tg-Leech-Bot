"""Metadata customisation. FFmpeg arguments for video containers, Mutagen for audio files.
Independent of rename / watermark / thumbnail logic."""
import logging
import re

from mutagen.easyid3 import EasyID3
from mutagen.easymp4 import EasyMP4Tags

log = logging.getLogger(__name__)

# File-level tags. MKV keeps every name; MP4 needs use_metadata_tags for unusual ones.
GLOBAL_TAGS = ("title", "artist", "author", "publisher", "studio", "channel", "source",
               "dubbed_by", "official_site", "genre", "copyright", "encoded_by",
               "comment", "custom_tag")
# Names that a normal MP4 can store without extra flags.
MP4_NATIVE = {"title", "artist", "genre", "copyright", "comment"}
# Audio files use a few different names.
AUDIO_NAMES = {"author": "composer", "publisher": "organization",
               "encoded_by": "encodedby", "official_site": "website"}

for _name in ("studio", "channel", "source", "dubbed_by", "custom_tag", "comment"):
    if _name not in EasyID3.valid_keys:
        EasyID3.RegisterTXXXKey(_name, _name.upper())
    if _name not in EasyMP4Tags.Get:
        EasyMP4Tags.RegisterFreeformKey(_name, _name.upper())
for _name in ("organization", "encodedby", "website", "composer"):
    if _name not in EasyMP4Tags.Get:
        EasyMP4Tags.RegisterFreeformKey(_name, _name.upper())


def _tags(meta: dict) -> dict[str, str]:
    """Filled file-level tags. Custom Tag accepts "NAME=value" to pick its own name."""
    tags = {k: meta[k] for k in GLOBAL_TAGS if meta.get(k)}
    if m := re.fullmatch(r"\s*([A-Za-z]\w{0,29})\s*=\s*(.+)", tags.get("custom_tag", "")):
        del tags["custom_tag"]
        tags.setdefault(m[1].lower(), m[2])  # never overrides a dedicated field
    return tags


def needs_mp4_tags(meta: dict) -> bool:
    return any(k not in MP4_NATIVE for k in _tags(meta))


def ffmpeg_args(meta: dict, mp4: bool = False) -> list[str]:
    clear = meta.get("clear_old", False)
    args: list[str] = []
    if clear:
        args += ["-map_metadata", "-1", "-map_chapters", "-1"]
    for key, value in _tags(meta).items():
        args += ["-metadata", f"{key}={value}"]

    # Per-stream names. "Audio Title" overrides "Audio" for the track title.
    audio, audio_title = meta.get("audio", ""), meta.get("audio_title", "")
    video, subtitle = meta.get("video_title", ""), meta.get("subtitle", "")
    streams = {"a": (audio_title or audio, audio or audio_title),
               "s": (subtitle, subtitle), "v": (video, video)}
    for st, (title, handler) in streams.items():
        if mp4:
            handler = title  # MP4 shows the handler name as the track name
        if title or clear:  # an empty value clears the old tag
            args += [f"-metadata:s:{st}", f"title={title}"]
        if handler:
            args += [f"-metadata:s:{st}", f"handler_name={handler}"]
    return args


def tag_audio(path, meta: dict) -> bool:
    """Write the tags into an audio file. Returns False if unsupported."""
    try:
        import mutagen

        f = mutagen.File(str(path), easy=True)
        if f is None:
            return False
        if meta.get("clear_old"):
            f.delete()
            f = mutagen.File(str(path), easy=True)
        if f.tags is None:
            f.add_tags()
        tags = _tags(meta)
        if meta.get("audio_title"):
            tags["title"] = meta["audio_title"]
        for key, value in tags.items():
            try:
                f[AUDIO_NAMES.get(key, key)] = value
            except (KeyError, ValueError):
                log.info("tag %s not supported by this format", key)
        f.save()
        return True
    except Exception as e:
        log.warning("audio tagging failed: %s", e)
        return False
