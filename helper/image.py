"""Pillow helpers for thumbnails and circular logos."""
import io

from PIL import Image, ImageDraw, ImageOps

import config


def _open(data: bytes) -> Image.Image:
    return ImageOps.exif_transpose(Image.open(io.BytesIO(data)))


def make_thumbnail(data: bytes) -> bytes:
    """Highest-quality JPEG that fits THUMB_MAX_PX / THUMB_MAX_KB (never upscaled)."""
    im = _open(data)
    if im.mode in ("RGBA", "LA", "P"):  # transparent areas -> white, not black
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, (255, 255, 255))
        bg.paste(im, mask=im.getchannel("A"))
        im = bg
    else:
        im = im.convert("RGB")
    if max(im.size) > config.THUMB_MAX_PX:
        im.thumbnail((config.THUMB_MAX_PX, config.THUMB_MAX_PX), Image.Resampling.LANCZOS)
    for quality in (95, 92, 90, 87, 85, 80, 75, 70, 60, 50):
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=quality, subsampling=0, optimize=True)
        if buf.tell() <= config.THUMB_MAX_KB * 1024:
            return buf.getvalue()
    raise ValueError("thumbnail too large")


def make_logo_source(data: bytes) -> bytes:
    """Stored original logo (PNG, max 512px). Shape is applied at render time."""
    im = _open(data).convert("RGBA")
    im.thumbnail((512, 512))
    buf = io.BytesIO()
    im.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def render_logo(data: bytes, shape: str, size: int = 256) -> bytes:
    """shape: off (as-is) | circle (centre crop) | border (circle + white ring)."""
    im = _open(data).convert("RGBA")
    if shape == "off":
        out = im
    else:
        big = size * 4  # supersample for smooth edges
        out = ImageOps.fit(im, (big, big), centering=(0.5, 0.5))
        mask = Image.new("L", (big, big), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, big - 1, big - 1), fill=255)
        out.putalpha(mask)
        if shape == "border":
            ImageDraw.Draw(out).ellipse(
                (0, 0, big - 1, big - 1), outline=(255, 255, 255, 255), width=big // 28
            )
        out = out.resize((size, size), Image.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, "PNG")
    return buf.getvalue()
