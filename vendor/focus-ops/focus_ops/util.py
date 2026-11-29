from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any


def _xdg(env: str, default: str) -> Path:
    value = os.environ.get(env)
    return Path(value) if value else Path.home() / default


def state_dir() -> Path:
    path = _xdg("XDG_STATE_HOME", ".local/state") / "focus-ops"
    path.mkdir(parents=True, exist_ok=True)
    return path


def cache_dir() -> Path:
    path = _xdg("XDG_CACHE_HOME", ".cache") / "focus-ops"
    path.mkdir(parents=True, exist_ok=True)
    return path


def config_dir() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / "focus-ops"


def runtime_dir() -> Path:
    value = os.environ.get("XDG_RUNTIME_DIR")
    base = Path(value) if value else state_dir()
    path = base / "focus-ops"
    path.mkdir(parents=True, exist_ok=True)
    return path


def atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=1, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def now() -> float:
    return time.time()


def today_epoch() -> int:
    return int(time.time())


def which(name: str) -> str | None:
    return shutil.which(name)


def fmt_duration(seconds: float) -> str:
    seconds = max(0, int(round(seconds)))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


_DURATION_RE = re.compile(
    r"^(?:(?P<h>\d+)\s*h)?(?:(?P<m>\d+)\s*m(?:in)?)?(?:(?P<s>\d+)\s*s)?$",
    re.IGNORECASE,
)


def parse_duration(value: str | int | float) -> float:
    if isinstance(value, (int, float)):
        return float(value) * 60.0
    text = str(value).strip()
    if not text:
        raise ValueError("empty duration")
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        return float(text) * 60.0
    match = re.fullmatch(r"(?:(?P<h>\d+):)?(?P<m>\d+):(?P<s>\d+)", text)
    if match:
        hours = int(match.group("h") or 0)
        return hours * 3600 + int(match.group("m")) * 60 + int(match.group("s"))
    match = _DURATION_RE.fullmatch(text.replace(" ", ""))
    if match and any(match.groupdict().values()):
        hours = int(match.group("h") or 0)
        minutes = int(match.group("m") or 0)
        seconds = int(match.group("s") or 0)
        return hours * 3600 + minutes * 60 + seconds
    raise ValueError(f"cannot parse duration: {value!r}")


def slugify(value: str, limit: int = 60) -> str:
    text = re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip("-")
    return (text[:limit] or "item").lower()


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def tail(text: str, limit: int = 4000) -> str:
    if len(text) <= limit:
        return text
    return text[-limit:]


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for key, value in override.items():
        if isinstance(result.get(key), dict) and isinstance(value, dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result
