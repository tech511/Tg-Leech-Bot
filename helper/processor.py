"""Assembles one FFmpeg command from independent parts (watermark filter + metadata args).
Falls back to safer variants (no subtitles, AAC audio) if the container rejects the streams."""
import logging
from pathlib import Path

import config
from helper import ffmpeg, metadata, watermark
from helper.ffmpeg import FFmpegError

log = logging.getLogger(__name__)


async def process_video(src: Path, dst: Path, *, wm: dict, meta: dict, info: dict,
                        workdir: Path, font_path: str | None, use_text: bool,
                        use_logo: bool, use_meta: bool, on_progress=None, cancel=None) -> None:
    use_wm = use_text or use_logo
    flt = watermark.build_filter(wm, info, font_path, use_text, use_logo, config.WM_MAX_HEIGHT) if use_wm else ""
    ext = dst.suffix.lower()
    mp4_like = ext in (".mp4", ".m4v", ".mov")
    meta_args = metadata.ffmpeg_args(meta, mp4=mp4_like) if use_meta else []

    last: Exception | None = None
    for with_subs, acodec in ((True, "copy"), (False, "copy"), (False, "aac")):
        if with_subs and not info.get("subs"):
            continue  # identical to the next attempt
        args = ["-i", str(src)]
        if use_logo:
            args += ["-i", "logo.png"]
        if use_wm:
            args += ["-filter_complex", flt, "-map", "[vout]"]
            vcodec = ["-c:v", "libx264", "-preset", config.FFMPEG_PRESET,
                      "-crf", config.FFMPEG_CRF, "-pix_fmt", "yuv420p"]
        else:
            args += ["-map", "0:V" if use_meta else "0:v"]  # V = without old cover art
            vcodec = ["-c:v", "copy"]
        args += ["-map", "0:a?"]
        if with_subs:
            args += ["-map", "0:s?"]
        args += vcodec + ["-c:a", acodec]
        if acodec == "aac":
            args += ["-b:a", "192k"]
        if with_subs:
            args += ["-c:s", "mov_text" if mp4_like else "copy"]
        args += meta_args
        if use_meta:
            args += metadata.language_args(info, with_subs)
        if mp4_like:
            flags = "+faststart"
            if use_meta and metadata.needs_mp4_tags(meta):
                flags += "+use_metadata_tags"  # otherwise MP4 silently drops them
            args += ["-movflags", flags]
        args += ["-threads", str(config.FFMPEG_THREADS), "-max_muxing_queue_size", "1024", str(dst)]

        try:
            await ffmpeg.run(args, cwd=workdir, duration=info.get("duration", 0),
                             on_progress=on_progress, cancel=cancel)
            return
        except FFmpegError as e:
            last = e
            dst.unlink(missing_ok=True)
            log.warning("ffmpeg attempt failed (subs=%s, audio=%s): %s", with_subs, acodec, e)
    raise last or FFmpegError("ffmpeg failed")


async def to_mp3(src: Path, dst: Path, *, duration: float, workdir: Path,
                 on_progress=None, cancel=None) -> None:
    """Keep only the first audio track, as MP3."""
    args = ["-i", str(src), "-map", "0:a:0", "-vn", "-c:a", "libmp3lame", "-q:a", "2",
            "-threads", str(config.FFMPEG_THREADS), str(dst)]
    await ffmpeg.run(args, cwd=workdir, duration=duration or 0,
                     on_progress=on_progress, cancel=cancel)
