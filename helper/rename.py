"""Rename + prefix logic. Detects season / episode / quality from the old name
and fills them into the user's format. Independent of every other feature."""
import re

_BAD = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_SE = [
    re.compile(r"(?<![A-Za-z])S(?:eason)?[\s._-]*(\d{1,2})[\s._-]*E(?:p(?:isode)?)?[\s._-]*(\d{1,4})(?!\d)", re.I),
    re.compile(r"(?<!\d)(\d{1,2})x(\d{1,4})(?!\d)", re.I),
]
_EP = [
    re.compile(r"(?<![A-Za-z])(?:episode|ep|e)[\s._-]*(\d{1,4})(?!\d)", re.I),
    re.compile(r"\s-\s(\d{1,3})(?=[\s.\[(]|$)"),
]
_Q = re.compile(r"(?<![A-Za-z0-9])(2160p|1440p|1080p|720p|576p|480p|360p|240p|4k|8k)(?![A-Za-z0-9])", re.I)
PLACEHOLDER = re.compile(r"\{\s*(season episode|quality|season|episode|name)\s*\}", re.I)


def detect(*sources: str) -> dict:
    info = {"season": None, "episode": None, "quality": None}
    for text in sources:
        if not text:
            continue
        if info["episode"] is None:
            for rx in _SE:
                m = rx.search(text)
                if m:
                    info["season"], info["episode"] = int(m.group(1)), int(m.group(2))
                    break
            else:
                for rx in _EP:
                    m = rx.search(text)
                    if m:
                        info["episode"] = int(m.group(1))
                        break
        if info["quality"] is None:
            m = _Q.search(text)
            if m:
                q = m.group(1)
                info["quality"] = q.upper() if q.lower().endswith("k") else q.lower()
    if info["episode"] is not None and info["season"] is None:
        info["season"] = 1
    return info


def apply_rename(template: str, stem: str, caption: str = "") -> str:
    info = detect(stem, caption.splitlines()[0] if caption else "")
    se = f"S{info['season']} E{info['episode']}" if info["episode"] is not None else ""
    values = {
        "season episode": se,
        "season": str(info["season"] or ""),
        "episode": str(info["episode"] or ""),
        "quality": info["quality"] or "",
        "name": stem,
    }
    out = PLACEHOLDER.sub(lambda m: values[m.group(1).lower()], template)
    return re.sub(r"\s+", " ", out).strip() or stem


def split_ext(name: str) -> tuple[str, str]:
    """A format may end with .mkv / .mp4 / .mp3 to choose the output type."""
    m = re.search(r"\s*\.(mkv|mp4|mp3)\s*$", name, re.I)
    return (name[: m.start()], "." + m[1].lower()) if m else (name, "")


def apply_prefix(prefix: str, stem: str) -> str:
    return f"{prefix.strip()} {stem}".strip()


def finalize(stem: str, ext: str) -> str:
    """Sanitise and keep the original extension."""
    stem = _BAD.sub("", stem).strip(" .")[:180] or "file"
    if ext and stem.lower().endswith(ext.lower()):
        stem = stem[: -len(ext)] or "file"
    return stem + ext
