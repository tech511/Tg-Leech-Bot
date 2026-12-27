"""Thin async wrapper around ffprobe/ffmpeg with progress and cancellation."""
import asyncio
import contextlib
import json
import logging
from pathlib import Path

import config
from helper.session import Cancelled

log = logging.getLogger(__name__)
_sem = asyncio.Semaphore(config.MAX_FFMPEG_JOBS)


class FFmpegError(Exception):
    pass


def _languages(streams: list, kind: str) -> list[str]:
    return [s.get("tags", {}).get("language", "") for s in streams if s.get("codec_type") == kind]


async def probe(path: Path) -> dict:
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffprobe", "-v", "error", "-print_format", "json",
            "-show_streams", "-show_format", str(path),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        out, _ = await proc.communicate()
        data = json.loads(out or b"{}")
    except (FileNotFoundError, json.JSONDecodeError):
        data = {}
    streams = data.get("streams", [])
    video = next(
        (s for s in streams
         if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")),
        None,
    )
    try:
        duration = float(data.get("format", {}).get("duration") or 0)
    except ValueError:
        duration = 0.0
    return {
        "has_video": video is not None,
        "width": int(video.get("width") or 0) if video else 0,
        "height": int(video.get("height") or 0) if video else 0,
        "duration": duration,
        "audio": sum(s.get("codec_type") == "audio" for s in streams),
        "subs": sum(s.get("codec_type") == "subtitle" for s in streams),
        "audio_langs": _languages(streams, "audio"),
        "sub_langs": _languages(streams, "subtitle"),
    }


async def run(args: list[str], *, cwd: Path, duration: float = 0, on_progress=None,
              cancel: asyncio.Event | None = None) -> None:
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-nostdin",
           "-nostats", "-progress", "pipe:1", *args]
    async with _sem:
        proc = await asyncio.create_subprocess_exec(
            *cmd, cwd=str(cwd),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        err_task = asyncio.create_task(proc.stderr.read())

        async def pump() -> None:
            async for raw in proc.stdout:
                line = raw.decode(errors="ignore").strip()
                if cancel is not None and cancel.is_set():
                    raise Cancelled()
                if line.startswith("out_time_us=") and on_progress and duration:
                    try:
                        t = int(line.split("=", 1)[1]) / 1_000_000
                    except ValueError:
                        continue
                    await on_progress(min(t / duration, 1.0))

        try:
            await asyncio.wait_for(pump(), config.FFMPEG_TIMEOUT)
            await proc.wait()
        except BaseException:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
            err_task.cancel()
            raise
        err = (await err_task).decode(errors="ignore").strip()
    if proc.returncode != 0:
        raise FFmpegError(err[-400:] or "ffmpeg failed")
