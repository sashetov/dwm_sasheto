from __future__ import annotations

import argparse
import json
import os
import re
import time
from pathlib import Path
from typing import Any

from . import x11
from .util import atomic_write_text, fmt_duration, parse_duration, which

OFF_VALUES = {"off", "never", "none", "disabled", "no"}


def config_path(explicit: str | None = None) -> Path:
    if explicit:
        return Path(explicit).expanduser()
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "dwm" / "lock-timeout"


def parse_setting(value: str) -> int:
    text = str(value).strip().lower()
    if not text:
        raise ValueError("empty timeout")
    if text in OFF_VALUES:
        return 0
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        seconds = int(round(float(text)))
    else:
        seconds = int(round(parse_duration(text)))
    if seconds < 0:
        raise ValueError("timeout must not be negative")
    return seconds


def format_setting(seconds: int) -> str:
    return "off" if seconds <= 0 else f"{seconds}s ({fmt_duration(seconds)})"


def read_setting(path: Path) -> int | None:
    try:
        raw = path.read_text(encoding="utf-8").splitlines()[0]
    except Exception:
        return None
    digits = re.sub(r"[^0-9]", "", raw)
    if not digits:
        return None
    return int(digits)


def write_setting(seconds: int, path: Path) -> None:
    atomic_write_text(path, f"{max(0, int(seconds))}\n")


def commands_for(seconds: int) -> list[list[str]]:
    if seconds <= 0:
        return [["xset", "s", "off"], ["xset", "-dpms"]]
    return [
        ["xset", "s", "on"],
        ["xset", "s", str(int(seconds)), "0"],
        ["xset", "dpms", "0", "0", str(int(seconds))],
    ]


def apply_setting(seconds: int) -> list[tuple[list[str], int, str]]:
    if not x11.display_available():
        return []
    results: list[tuple[list[str], int, str]] = []
    for command in commands_for(seconds):
        code, _out, err = x11.run(command)
        results.append((command, code, err))
    return results


def active_focus_session() -> dict[str, Any] | None:
    base = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))
    path = base / "focus-ops" / "active.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    try:
        if float(data.get("end", 0)) <= time.time():
            return None
    except (TypeError, ValueError):
        return None
    if data.get("status") not in (None, "running"):
        return None
    return data


def live_setting() -> dict[str, Any] | None:
    if not x11.display_available() or not which("xset"):
        return None
    text = x11.xset_query()
    if not text:
        return None
    state = x11.parse_xset(text)
    state["raw"] = text
    return state


def xss_lock_running() -> bool:
    code, _out, _err = x11.run(["pgrep", "-x", "xss-lock"])
    return code == 0


def status_text(path: Path) -> str:
    lines: list[str] = []
    if path.exists():
        lines.append(f"file:  {path} = {format_setting(read_setting(path) or 0)}")
    else:
        lines.append(f"file:  {path} (missing; dwm-idle defaults to 300)")
    live = live_setting()
    if live is None:
        lines.append("live:  unavailable (DISPLAY unset, xset missing, or X error)")
        return "\n".join(lines) + "\n"
    lines.append(
        "live:  screensaver "
        f"{live['screensaver_timeout']}s ({fmt_duration(live['screensaver_timeout'])}), "
        f"DPMS {'enabled' if live['dpms_enabled'] else 'disabled'}, "
        f"DPMS off {live['dpms_off']}s ({fmt_duration(live['dpms_off'])})"
    )
    if xss_lock_running():
        lines.append("locker: xss-lock running")
    else:
        lines.append("locker: xss-lock NOT running; live timeout will not lock until dwm-idle starts it")
    return "\n".join(lines) + "\n"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dwm-lock-timeout",
        description=(
            "Set the normal DWM idle lock timeout. Writes ~/.config/dwm/lock-timeout "
            "and applies xset/DPMS immediately. Bare numbers are seconds; use 10m, 1h, "
            "01:30:00, or off."
        ),
    )
    parser.add_argument(
        "timeout",
        nargs="?",
        help="e.g. 600, 10m, 1h, 01:30:00, off",
    )
    parser.add_argument("--status", action="store_true", help="show file and live values")
    parser.add_argument("--path", help="override the lock-timeout file (testing/custom)")
    parser.add_argument("--dry-run", action="store_true", help="print without writing/applying")
    parser.add_argument("--no-apply", action="store_true", help="write the file but do not change X")
    parser.add_argument(
        "--force",
        action="store_true",
        help="allow changing the timeout while a focus-ops session is active",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    path = config_path(args.path)
    if args.status or args.timeout is None:
        print(status_text(path), end="")
        return 0
    try:
        seconds = parse_setting(args.timeout)
    except ValueError as exc:
        print(f"dwm-lock-timeout: {exc}")
        return 2
    if seconds and seconds < 30:
        print("dwm-lock-timeout: warning: timeout under 30s")
    active = active_focus_session()
    if active and not args.force:
        print(
            "dwm-lock-timeout: a focus-ops session is active "
            f"({active.get('id')}); refusing to change the normal timeout "
            "without --force"
        )
        return 2
    if args.dry_run:
        print(f"would write {path}: {seconds}")
        for command in commands_for(seconds):
            print("  " + " ".join(command))
        return 0
    write_setting(seconds, path)
    applied = [] if args.no_apply else apply_setting(seconds)
    print(f"wrote {path}: {format_setting(seconds)}")
    if args.no_apply:
        print("not applied live (--no-apply); new sessions will use it")
    elif not x11.display_available():
        print("DISPLAY unset; saved only")
    else:
        for command, code, err in applied:
            if code != 0:
                print(f"warning: {' '.join(command)} failed: {err.strip()}")
        if not xss_lock_running():
            print("warning: xss-lock is not running; live lock will not occur")
        print("applied live")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
