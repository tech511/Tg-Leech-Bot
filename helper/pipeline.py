"""Download -> customise -> upload for ONE file. Used by /leech and /batch.
Each customisation is applied by its own module; this file only orchestrates."""
import asyncio
import logging
import shutil
import time
from dataclasses import dataclass, field
from itertools import count
from pathlib import Path

from pyrogram import Client
from pyrogram.errors import RPCError

import config
from database.setting_info import META_FIELDS, db
from helper import cleanup, ffmpeg, image, metadata, processor, rename, uploader, usage
from helper.downloader import download
from helper.media import AUDIO_EXT, VIDEO_EXT, MediaInfo, split_name
from helper.progress import Progress, human_size, human_time
from helper.session import Cancelled, Session, UserError, gate
from helper.ui import tl

log = logging.getLogger(__name__)


@dataclass
class Result:
    ok: bool = False
    cancelled: bool = False
    name: str = ""
    size: int = 0
    error: str = ""
    seconds: float = 0.0
    notes: list[str] = field(default_factory=list)


_run_ids = count(1)


async def run_one(bot: Client, session: Session, media: MediaInfo, *,
                  reserved: bool = False, **kw) -> Result:
    """reserved=True: the task scheduler already took room for this file."""
    if reserved:
        return await _run_one(bot, session, media, **kw)
    cost = await gate.acquire(media.size, kw.get("cancel") or session.cancel)
    if cost is None:
        return Result(ok=False, cancelled=True)
    try:
        return await _run_one(bot, session, media, **kw)
    finally:
        gate.release(cost)


async def _run_one(bot: Client, session: Session, media: MediaInfo, *, chat_id: int,
                  status_id: int, files_left: str = "", markup=None,
                  new_name: str = "", settings: dict | None = None, dest: int | None = None,
                  thumb_file: Path | None = None, cancel: asyncio.Event | None = None) -> Result:
    """settings / dest / thumb_file are the frozen values of a queued task.
    Without them (/leech) the live saved settings are used."""
    cancel = cancel or session.cancel
    t0 = time.monotonic()
    res = Result(name=media.name)
    uid = session.user_id
    # unique even if two tasks process the same file at the same moment
    workdir = session.workdir(f"{media.message_id}_{int(t0)}_{next(_run_ids)}")
    dest_chat, channel_msg = chat_id, None
    prog = None
    try:
        s = settings or await db.get(uid)
        if dest:
            dest_chat = dest
        elif s["channel"]["enabled"] and s["channel"]["id"]:
            dest_chat = s["channel"]["id"]

        targets = [(chat_id, status_id)]
        if dest_chat != chat_id:  # live progress also goes to the target channel
            try:
                channel_msg = await bot.send_message(dest_chat, tl("<b>Starting…</b>"))
            except RPCError:
                raise UserError("Cannot post in the target channel. Make the bot an admin there.")
            await cleanup.track(dest_chat, channel_msg.id)
            targets.append((dest_chat, channel_msg.id))
        prog = Progress(bot, targets, media.name, cancel=cancel,
                        markup=markup, files_left=files_left)
        prog.user_id = uid

        # ── safety checks ───────────────────────────────────────────────
        if media.size and media.size > config.MAX_FILE_SIZE:
            raise UserError(f"File is too big ({human_size(media.size)}). "
                            f"Limit: {human_size(config.MAX_FILE_SIZE)}.")
        free = shutil.disk_usage(config.TEMP_DIR).free
        if media.size and free < media.size * 2.2 + 100 * config.MB:
            raise UserError("Not enough free disk space for this file.")

        # ── download ────────────────────────────────────────────────────
        stem, ext = split_name(media)  # adds an extension if the file has none
        src = workdir / f"source{ext or '.bin'}"
        await download(bot, media, src, prog)

        # ── decide what applies ─────────────────────────────────────────
        is_video = media.kind == "video" or ext.lower() in VIDEO_EXT
        info = await ffmpeg.probe(src) if is_video else {}
        if is_video and not info.get("has_video"):
            is_video, info = False, {}
        is_audio = (media.kind == "audio" or ext.lower() in AUDIO_EXT) and not is_video

        wm, meta = s["watermark"], s["metadata"]
        use_text = wm["enabled"] and bool(wm["text"])
        use_logo = wm["enabled"] and wm["logo"]
        use_meta = meta["enabled"] and any(meta[k] for k in META_FIELDS)

        if (use_text or use_logo) and not is_video:
            res.notes.append("Watermark skipped (not a video)")
            use_text = use_logo = False
        if use_meta and not (is_video or is_audio):
            res.notes.append("Metadata skipped (unsupported file type)")
            use_meta = False

        # ── rename -> prefix (independent steps) ────────────────────────
        new_stem = stem
        if new_name:  # /custom_leech sequence: the old name is ignored
            new_stem = new_name
        elif s["rename"]["enabled"] and s["rename"]["format"]:
            new_stem = rename.apply_rename(s["rename"]["format"], stem, media.caption)
        wanted = ""
        if new_stem != stem:
            new_stem, wanted = rename.split_ext(new_stem)
        if s["prefix"]["enabled"] and s["prefix"]["text"]:
            new_stem = rename.apply_prefix(s["prefix"]["text"], new_stem)
        out_ext = ext
        if wanted and (is_video or (is_audio and wanted == ".mp3")):
            out_ext = wanted
        to_mp3 = out_ext == ".mp3" and ext.lower() != ".mp3" and (is_video or is_audio)
        if to_mp3 and (use_text or use_logo):
            res.notes.append("Watermark skipped (MP3 has no picture)")
            use_text = use_logo = False
        if (use_text or use_logo) and out_ext.lower() == ".webm":
            out_ext = ".mkv"
        remux = is_video and not to_mp3 and out_ext.lower() != ext.lower()
        out_dir = workdir / "out"
        out_dir.mkdir()
        dst = out_dir / rename.finalize(new_stem, out_ext)

        # ── process ─────────────────────────────────────────────────────
        if to_mp3:
            await prog.update(0, 1000, "Processing", as_bytes=False, force=True)

            async def on_mp3(frac: float) -> None:
                await prog.update(int(frac * 1000), 1000, "Processing", as_bytes=False)

            await processor.to_mp3(src, dst, duration=(info or {}).get("duration") or media.duration,
                                   workdir=workdir, on_progress=on_mp3, cancel=cancel)
            if use_meta:
                await asyncio.to_thread(metadata.tag_audio, dst, meta)
        elif is_video and (use_text or use_logo or use_meta or remux):
            if use_logo:
                raw = await db.get_asset(uid, "logo")
                if raw:
                    png = await asyncio.to_thread(image.render_logo, raw, wm["logo_shape"])
                    (workdir / "logo.png").write_bytes(png)
                else:
                    use_logo = False
            if use_text:
                (workdir / "wm.txt").write_text(wm["text"], encoding="utf-8")
            fonts = config.available_fonts()
            font_path = fonts.get(wm["font"]) or next(iter(fonts.values()), None)

            async def on_ff(frac: float) -> None:
                await prog.update(int(frac * 1000), 1000, "Processing", as_bytes=False)

            await prog.update(0, 1000, "Processing", as_bytes=False, force=True)
            await processor.process_video(
                src, dst, wm=wm, meta=meta, info=info, workdir=workdir, font_path=font_path,
                use_text=use_text, use_logo=use_logo, use_meta=use_meta,
                on_progress=on_ff, cancel=cancel,
            )
            new_info = await ffmpeg.probe(dst)  # real size/duration after re-encode
            info = new_info if new_info.get("has_video") else info
        elif is_audio and use_meta:
            await asyncio.to_thread(shutil.copyfile, src, dst)
            if not await asyncio.to_thread(metadata.tag_audio, dst, meta):
                res.notes.append("Metadata not supported for this audio format")
        else:
            await asyncio.to_thread(shutil.move, str(src), str(dst))

        size = dst.stat().st_size
        if size > config.UPLOAD_LIMIT:
            raise UserError(f"Final file is {human_size(size)} - above Telegram's "
                            f"{human_size(config.UPLOAD_LIMIT)} upload limit.")

        # ── upload ──────────────────────────────────────────────────────
        thumb = thumb_file
        if settings is None and s["thumb"]["enabled"] and s["thumb"]["set"]:
            data = await db.get_asset(uid, "thumb")
            if data:
                thumb = workdir / "thumb.jpg"
                thumb.write_bytes(data)
        caption = tl("<b>{name}</b>", name=dst.name)  # caption keeps the full name
        short = rename.fit_name(dst.name)
        if short != dst.name:
            dst = dst.rename(dst.with_name(short))
        try:
            await uploader.upload(bot, dest_chat, dst, kind="audio" if to_mp3 else media.kind, caption=caption,
                                  thumb=thumb, info=info or {"duration": media.duration,
                                                             "width": media.width,
                                                             "height": media.height},
                                  progress=prog, cancel=cancel)
        except RPCError as e:
            raise UserError(f"Upload failed: {str(e)[:150]}")
        if cancel.is_set():
            raise Cancelled()

        res.ok, res.name, res.size = True, dst.name, size

    except (Cancelled, asyncio.CancelledError) as e:
        res.cancelled = True
        if isinstance(e, asyncio.CancelledError):
            raise
    except UserError as e:
        res.error = str(e)
    except Exception as e:
        if cancel.is_set():
            res.cancelled = True
        else:
            log.exception("processing failed for %s", media.name)
            res.error = f"{type(e).__name__}: {str(e)[:150]}"
    finally:
        res.seconds = time.monotonic() - t0
        await usage.flush()  # never raises
        if prog is not None:
            await prog.close()
        await session.remove(workdir)  # always clean temp files
        if channel_msg:
            if not await cleanup.delete_progress(bot, dest_chat, channel_msg.id):
                res.notes.append("A progress message is stuck in the channel. "
                                 "Give the bot the Delete Messages right.")
    return res


def finish_text(res: Result) -> str:
    if res.ok:
        text = tl("<b>✅ Upload Completed</b>\n\n<code>{name}</code>\n"
                  "<b>Size:</b> {size}\n<b>Time:</b> {time}",
                  name=res.name, size=human_size(res.size), time=human_time(res.seconds))
        for note in res.notes:
            text += "\n" + tl("⚠️ {n}", n=note)
        return text
    if res.cancelled:
        return tl("<b>🚫 Cancelled</b>\n\n<code>{name}</code>", name=res.name)
    return tl("<b>❌ Failed</b>\n\n<code>{name}</code>\n{err}", name=res.name, err=res.error)
