from __future__ import annotations

import os
import re
import subprocess
from typing import Any

from .util import which


def run(command: list[str], timeout: float = 5.0) -> tuple[int, str, str]:
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return result.returncode, result.stdout, result.stderr
    except Exception as exc:
        return 1, "", str(exc)


def xset_query() -> str:
    code, out, err = run(["xset", "q"])
    return out if code == 0 else err


def parse_xset(text: str) -> dict[str, Any]:
    state: dict[str, Any] = {
        "screensaver_timeout": 600,
        "screensaver_cycle": 600,
        "prefer_blanking": True,
        "dpms_enabled": True,
        "dpms_standby": 0,
        "dpms_suspend": 0,
        "dpms_off": 300,
    }
    match = re.search(r"prefer blanking:\s*(yes|no)", text)
    if match:
        state["prefer_blanking"] = match.group(1) == "yes"
    match = re.search(r"timeout:\s*(\d+)\s+cycle:\s*(\d+)", text)
    if match:
        state["screensaver_timeout"] = int(match.group(1))
        state["screensaver_cycle"] = int(match.group(2))
    match = re.search(
        r"Standby:\s*(\d+)\s+Suspend:\s*(\d+)\s+Off:\s*(\d+)", text
    )
    if match:
        state["dpms_standby"] = int(match.group(1))
        state["dpms_suspend"] = int(match.group(2))
        state["dpms_off"] = int(match.group(3))
    if re.search(r"DPMS is Disabled", text):
        state["dpms_enabled"] = False
    return state


def save_xset() -> dict[str, Any]:
    text = xset_query()
    state = parse_xset(text)
    state["raw"] = text
    return state


def apply_focus_xset() -> None:
    run(["xset", "s", "off"])
    run(["xset", "-dpms"])
    run(["xset", "s", "noblank"])


def restore_xset(state: dict[str, Any] | None) -> None:
    if not state:
        apply_focus_xset()
        return
    timeout = int(state.get("screensaver_timeout", 600))
    cycle = int(state.get("screensaver_cycle", 600))
    run(["xset", "s", str(timeout), str(cycle)])
    run(["xset", "s", "on" if timeout > 0 else "off"])
    run(["xset", "s", "blank" if state.get("prefer_blanking", True) else "noblank"])
    if state.get("dpms_enabled", True):
        run(["xset", "+dpms"])
        run(
            [
                "xset",
                "dpms",
                str(int(state.get("dpms_standby", 0))),
                str(int(state.get("dpms_suspend", 0))),
                str(int(state.get("dpms_off", 300))),
            ]
        )
    else:
        run(["xset", "-dpms"])


def reset_screensaver() -> None:
    run(["xset", "s", "reset"])


def monitors() -> list[dict[str, Any]]:
    code, out, _ = run(["xrandr", "--listmonitors"])
    if code != 0:
        return []
    result: list[dict[str, Any]] = []
    pattern = re.compile(
        r"^\s*(\d+):\s+(\+?\*?)(\S+)\s+(\d+)/\d+x(\d+)/\d+\+(-?\d+)\+(-?\d+)"
    )
    for line in out.splitlines():
        match = pattern.match(line)
        if not match:
            continue
        flags = match.group(2)
        result.append(
            {
                "index": int(match.group(1)),
                "primary": "*" in flags,
                "name": match.group(3),
                "width": int(match.group(4)),
                "height": int(match.group(5)),
                "x": int(match.group(6)),
                "y": int(match.group(7)),
            }
        )
    return result


def bounding_box(screens: list[dict[str, Any]]) -> tuple[int, int, int, int]:
    if not screens:
        return 0, 0, 0, 0
    left = min(s["x"] for s in screens)
    top = min(s["y"] for s in screens)
    right = max(s["x"] + s["width"] for s in screens)
    bottom = max(s["y"] + s["height"] for s in screens)
    return left, top, right - left, bottom - top


def dunst_paused() -> bool | None:
    if not which("dunstctl"):
        return None
    code, out, _ = run(["dunstctl", "is-paused"])
    if code != 0:
        return None
    return out.strip().lower() == "true"


def set_dunst_paused(paused: bool) -> None:
    if which("dunstctl"):
        run(["dunstctl", "set-paused", "true" if paused else "false"])


def lock_session() -> None:
    if which("loginctl"):
        run(["loginctl", "lock-session"], timeout=10)


def display_available() -> bool:
    return bool(os.environ.get("DISPLAY"))


def session_type() -> str:
    return os.environ.get("XDG_SESSION_TYPE", "")


def current_desktop() -> str:
    return os.environ.get("XDG_CURRENT_DESKTOP", "") or os.environ.get(
        "DESKTOP_SESSION", ""
    )


def inhibitor_command(command: list[str], why: str) -> list[str] | None:
    if not which("systemd-inhibit"):
        return None
    return [
        "systemd-inhibit",
        "--what=idle:sleep",
        "--who=focus-ops",
        f"--why={why}",
        "--mode=block",
        "--",
        *command,
    ]
