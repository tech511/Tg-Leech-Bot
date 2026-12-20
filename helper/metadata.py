"""Metadata customisation. FFmpeg arguments for video containers, Mutagen for audio files.
Independent of rename / watermark / thumbnail logic."""
import logging

log = logging.getLogger(__name__)


def ffmpeg_args(meta: dict) -> list[str]:
    clear = meta.get("clear_old", False)
    args: list[str] = []
    if clear:
        args += ["-map_metadata", "-1", "-map_chapters", "-1"]
    for key in ("title", "artist", "author"):
        if meta.get(key):
            args += ["-metadata", f"{key}={meta[key]}"]
    # per-stream titles (an empty value clears the old tag)
    streams = {"a": meta.get("audio", ""), "s": meta.get("subtitle", ""), "v": ""}
    for st, value in streams.items():
        if value or clear:
            args += [f"-metadata:s:{st}", f"title={value}"]
        if value and st in ("a", "s"):
            args += [f"-metadata:s:{st}", f"handler_name={value}"]
    return args


def tag_audio(path, meta: dict) -> bool:
    """Write title/artist/author(composer) into an audio file. Returns False if unsupported."""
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
        for key, tag in (("title", "title"), ("artist", "artist"), ("author", "composer")):
            if meta.get(key):
                try:
                    f[tag] = meta[key]
                except KeyError:
                    pass
        f.save()
        return True
    except Exception as e:
        log.warning("audio tagging failed: %s", e)
        return False
