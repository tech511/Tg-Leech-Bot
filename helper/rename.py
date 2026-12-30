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

# {total episode [360-400]} : running number across seasons, starting at 360
TOTAL = re.compile(r"\{\s*total[\s_]*episode\s*(?:\[\s*(\d{1,5})\s*(?:-\s*(\d{1,5})\s*)?\])?\s*\}", re.I)
TOTAL_EXAMPLE = "{total episode [360-400]}"


def expand_total(template: str, offset: int = 0) -> str:
    """offset 0 = the first episode of the task. Keeps zero padding: [001] -> 001, 002."""
    return TOTAL.sub(lambda m: str(int(m[1]) + offset).zfill(len(m[1])) if m[1] else "", template)


def total_error(template: str) -> str:
    """A message if a {total episode} placeholder is incomplete, else ""."""
    for m in TOTAL.finditer(template):
        if not m[1]:
            return f"Give the start number, like {TOTAL_EXAMPLE}."
        if m[2] and int(m[2]) < int(m[1]):
            return "The end number is smaller than the start number."
    return ""


def total_overflow(template: str, last_offset: int) -> str:
    m = TOTAL.search(template)
    if m and m[1] and m[2] and int(m[1]) + last_offset > int(m[2]):
        return f"Total episode reaches {int(m[1]) + last_offset}, past your end number {m[2]}."
    return ""


def batch_offsets(sources: list[tuple[str, str]]) -> list[int]:
    """For /batch: (stem, caption) per file -> episode offset. Files of the same detected
    episode (480p, 720p …) share a number; files without one count one each."""
    seen: dict = {}
    offsets = []
    for i, (stem, caption) in enumerate(sources):
        info = detect(stem, caption.splitlines()[0] if caption else "")
        key = (info["season"], info["episode"]) if info["episode"] is not None else ("file", i)
        offsets.append(seen.setdefault(key, len(seen)))
    return offsets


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
    out = PLACEHOLDER.sub(lambda m: values[m.group(1).lower()], expand_total(template))
    return re.sub(r"\s+", " ", out).strip() or stem


def split_ext(name: str) -> tuple[str, str]:
    """A format may end with .mkv / .mp4 / .mp3 to choose the output type."""
    m = re.search(r"\s*\.(mkv|mp4|mp3)\s*$", name, re.I)
    return (name[: m.start()], "." + m[1].lower()) if m else (name, "")


# Telegram's server rewrites longer file names (spaces become "_", the end is cut).
MAX_FILE_NAME = 64


def fit_name(name: str, limit: int = MAX_FILE_NAME) -> str:
    """Shorten a file name by trimming the TITLE, keeping [prefix], episode, quality
    and extension."""
    if len(name) <= limit:
        return name
    dot = name.rfind(".")
    stem, ext = (name[:dot], name[dot:]) if dot > 0 else (name, "")
    episode = re.search(r"(?<![A-Za-z0-9])S\d{1,2}\s*E(?:P)?\s*\d{1,4}", stem)
    if episode:
        lead = re.match(r"(?:\[[^\]]*\]\s*-?\s*)?", stem[: episode.start()]).group()
        title = stem[len(lead): episode.start()].strip(" -_.")
        tail = stem[episode.start():]
        room = limit - len(lead) - len(tail) - len(ext) - 1
        if len(tail) + len(ext) > limit - len(lead):  # even without a title it's too long
            words = tail.split()
            tail = f"{episode.group()} {words[-1]}" if len(words) > 1 else tail
            room = limit - len(lead) - len(tail) - len(ext) - 1
        if len(title) > room:
            cut = title[: max(room, 0) + 1]
            title = (cut.rsplit(" ", 1)[0] if " " in cut else cut[: max(room, 0)]).rstrip(" -_.")
        short = lead + " ".join(p for p in (title, tail) if p)
        if len(short) + len(ext) <= limit:
            return short + ext
    return stem[: limit - len(ext)].rstrip(" -_.[") + ext


def apply_prefix(prefix: str, stem: str) -> str:
    return f"{prefix.strip()} {stem}".strip()


def finalize(stem: str, ext: str) -> str:
    """Sanitise and keep the original extension."""
    stem = _BAD.sub("", stem).strip(" .")[:180] or "file"
    if ext and stem.lower().endswith(ext.lower()):
        stem = stem[: -len(ext)] or "file"
    return stem + ext
