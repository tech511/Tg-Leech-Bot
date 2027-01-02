"""The file names a task will upload, worked out the same way the pipeline does it."""
from helper import rename
from helper.media import AUDIO_EXT, VIDEO_EXT, MediaInfo, split_name


def upload_name(settings: dict, media: MediaInfo, new_name: str = "") -> tuple[str, bool]:
    """(final file name, was the title shortened)"""
    stem, ext = split_name(media)
    new = stem
    r, prefix, wm = settings["rename"], settings["prefix"], settings["watermark"]
    if new_name:
        new = new_name
    elif r["enabled"] and r["format"]:
        new = rename.apply_rename(r["format"], stem, media.caption)
    wanted = ""
    if new != stem:
        new, wanted = rename.split_ext(new)
    if prefix["enabled"] and prefix["text"]:
        new = rename.apply_prefix(prefix["text"], new)
    is_video = media.kind == "video" or ext.lower() in VIDEO_EXT
    is_audio = (media.kind == "audio" or ext.lower() in AUDIO_EXT) and not is_video
    out_ext = ext
    if wanted and (is_video or (is_audio and wanted == ".mp3")):
        out_ext = wanted
    if wm["enabled"] and (wm["text"] or wm["logo"]) and is_video and out_ext.lower() == ".webm":
        out_ext = ".mkv"
    full = rename.finalize(new, out_ext)
    short = rename.fit_name(full)
    return short, short != full
