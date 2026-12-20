"""Pillow helpers for thumbnails and circular logos."""
import io

from PIL import Image, ImageDraw, ImageOps


def _open(data: bytes) -> Image.Image:
    return ImageOps.exif_transpose(Image.open(io.BytesIO(data)))


def make_thumbnail(data: bytes) -> bytes:
    """Telegram thumbnails: JPEG, <= 320px, < 200 KB."""
    im = _open(data).convert("RGB")
    im.thumbnail((320, 320))
    for quality in (90, 80, 70, 60, 50, 40):
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=quality, optimize=True)
        if buf.tell() <= 200 * 1024:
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
