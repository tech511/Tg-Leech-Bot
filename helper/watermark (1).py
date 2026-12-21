"""Builds the FFmpeg filter graph for text and/or logo watermarks.
Pure function - knows nothing about rename, metadata or thumbnails."""

# (code, arrow): first letter = vertical (t/m/b), second = horizontal (l/c/r); "c" = centre
POSITIONS = [
    ("tl", "↖"), ("tc", "⬆"), ("tr", "↗"),
    ("ml", "⬅"), ("c", "⏺"), ("mr", "➡"),
    ("bl", "↙"), ("bc", "⬇"), ("br", "↘"),
]
COLORS = ["white", "black", "red", "yellow", "green", "blue", "orange", "cyan"]
SIZES = [("XS", 2), ("S", 3), ("M", 4), ("L", 6), ("XL", 8)]  # % of video height
OPACITIES = [25, 50, 70, 100]
LOGO_SIZES = [8, 12, 16, 20]  # % of video height


def _split(pos: str) -> tuple[str, str]:
    return ("m", "c") if pos == "c" else (pos[0], pos[1])


def _quote(path: str) -> str:
    return path.replace("\\", "/").replace("'", "'\\''")


def build_filter(wm: dict, info: dict, font_path: str | None,
                 use_text: bool, use_logo: bool, max_h: int = 0) -> str:
    """Text is read from wm.txt and the logo from logo.png inside ffmpeg's cwd."""
    height = info.get("height") or 720
    margin = max(10, int(height * 0.03))
    vert, horiz = _split(wm["position"])
    opacity = wm["opacity"] / 100
    chain: list[str] = []
    cur = "0:v"
    if max_h and height > max_h:  # fewer pixels to encode = much faster
        chain.append(f"[0:v]scale=-2:{max_h}[s0]")
        cur, height = "s0", max_h
        margin = max(10, int(height * 0.03))

    if use_text:
        size = max(12, int(height * wm["size"] / 100))
        x = {"l": str(margin), "c": "(w-text_w)/2", "r": f"w-text_w-{margin}"}[horiz]
        y = {"t": str(margin), "m": "(h-text_h)/2", "b": f"h-text_h-{margin}"}[vert]
        font = f"fontfile='{_quote(font_path)}':" if font_path else ""
        draw = (
            f"drawtext={font}textfile=wm.txt:expansion=none:fontsize={size}:"
            f"fontcolor={wm['color']}@{opacity:.2f}:x={x}:y={y}:"
            "shadowcolor=black@0.4:shadowx=2:shadowy=2"
        )
        out = "t" if use_logo else "vout"
        chain.append(f"[{cur}]{draw}[{out}]")
        cur = out

    if use_logo:
        lh = max(16, int(height * wm["logo_size"] / 100))
        x = {"l": str(margin), "c": "(W-w)/2", "r": f"W-w-{margin}"}[horiz]
        y = {"t": str(margin), "m": "(H-h)/2", "b": f"H-h-{margin}"}[vert]
        chain.append(f"[1:v]format=rgba,scale=-2:{lh},colorchannelmixer=aa={opacity:.2f}[lg]")
        chain.append(f"[{cur}][lg]overlay={x}:{y}[vout]")

    return ";".join(chain)
