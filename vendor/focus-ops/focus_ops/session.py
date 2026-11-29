from __future__ import annotations

import copy
import random
import secrets
import time
import tomllib
from pathlib import Path
from typing import Any

from .anki import AnkiCollection
from .document import create_log_document, prepare_document
from .neetcode import build_problem_item, filter_problems, load_full_cache
from .util import (
    atomic_write_json,
    atomic_write_text,
    config_dir,
    deep_merge,
    fmt_duration,
    read_json,
    slugify,
    state_dir,
)

DEFAULT_PRESETS: dict[str, dict[str, Any]] = {
    "leetcode60": {
        "duration_min": 60,
        "mode": "problem",
        "source": "neetcode",
        "min_difficulty": "Medium",
        "count": 1,
        "pattern": None,
        "editor": True,
        "shuffle": True,
    },
    "study2h": {
        "duration_min": 120,
        "mode": "flash",
        "source": "anki",
        "decks": [
            "CS 7641 ML - OL Unit Quiz Practice",
            "CS7641 ML - Supervised Learning Flashcards",
            "CS7641 ML - Optimization & Uncertainty in Learning Flashcards",
        ],
        "tags_include": [],
        "tags_exclude": [],
        "due_only": False,
        "include_new": True,
        "dedupe_notes": True,
        "limit": 400,
        "shuffle": True,
        "on_queue_end": "finish",
    },
}

DEFAULT_CONFIG: dict[str, Any] = {
    "collection": None,
    "ui": {
        "font_family": "DejaVu Sans",
        "font_size": 16,
        "code_font": "DejaVu Sans Mono",
        "code_size": 14,
        "max_image_width": 900,
        "max_image_height": 620,
    },
    "lock": {
        "emergency_hold_seconds": 5,
        "regrab_seconds": 1,
        "fail_locked": False,
        "post_time_grace_seconds": 60,
        "pause_dunst": True,
        "inhibit": True,
    },
    "presets": DEFAULT_PRESETS,
}


def config_candidates(explicit: str | None = None) -> list[Path]:
    if explicit:
        return [Path(explicit).expanduser()]
    return [Path.cwd() / "focus-ops.toml", config_dir() / "config.toml"]


def load_config(explicit: str | None = None) -> dict[str, Any]:
    config = copy.deepcopy(DEFAULT_CONFIG)
    candidates = config_candidates(explicit)
    chosen = next((path for path in candidates if path.exists()), None)
    if explicit and chosen is None:
        raise FileNotFoundError(f"config not found: {explicit}")
    if chosen:
        with chosen.open("rb") as handle:
            data = tomllib.load(handle)
        config = deep_merge(config, data)
    return config


def get_preset(config: dict[str, Any], name: str) -> dict[str, Any]:
    presets = config.get("presets") or {}
    if name not in presets:
        available = ", ".join(sorted(presets))
        raise ValueError(f"unknown preset {name!r}; available: {available}")
    preset = copy.deepcopy(presets[name])
    preset["name"] = name
    return preset


def sessions_dir() -> Path:
    path = state_dir() / "sessions"
    path.mkdir(parents=True, exist_ok=True)
    return path


def session_path(session_id: str) -> Path:
    return sessions_dir() / f"{session_id}.json"


def session_work_dir(session_id: str) -> Path:
    path = sessions_dir() / session_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def new_session_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2)


def save_session(session: dict[str, Any]) -> Path:
    path = session_path(session["id"])
    atomic_write_json(path, session)
    return path


def load_session(session_id: str) -> dict[str, Any]:
    return read_json(session_path(session_id))


def last_session() -> dict[str, Any] | None:
    files = sorted(
        sessions_dir().glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True
    )
    if not files:
        return None
    return read_json(files[0])


def active_path() -> Path:
    return state_dir() / "active.json"


def load_active() -> dict[str, Any] | None:
    path = active_path()
    if not path.exists():
        return None
    try:
        return read_json(path)
    except Exception:
        return None


def write_active(data: dict[str, Any]) -> None:
    atomic_write_json(active_path(), data)


def update_active(**fields: Any) -> None:
    data = load_active() or {}
    data.update(fields)
    write_active(data)


def clear_active() -> None:
    path = active_path()
    if path.exists():
        path.unlink()


def build_session(
    preset: dict[str, Any],
    config: dict[str, Any],
    *,
    minutes: float | None = None,
    rng: random.Random | None = None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    rng = rng or random.Random()
    explicit_now = now_ts is not None
    now_ts = now_ts if explicit_now else time.time()
    session_id = new_session_id()
    source = str(preset.get("source", "anki"))
    mode = str(preset.get("mode", "flash"))
    duration_min = float(minutes if minutes is not None else preset.get("duration_min", 60))

    media_dir: str | None = None
    if source == "document" or mode == "document":
        document_path = preset.get("document")
        if not document_path:
            raise ValueError("document session requires a document path")
        prepared = prepare_document(
            document_path,
            session_work_dir(session_id),
            dpi=int(preset.get("dpi", 120)),
        )
        if not explicit_now:
            now_ts = time.time()
        exam_seconds = duration_min * 60
        grade_minutes = float(preset.get("grade_minutes", 10))
        grade_seconds = max(0.0, grade_minutes * 60)
        document = prepared.to_dict()
        document["title"] = prepared.source.stem
        document["source"] = str(prepared.source)
        return {
            "id": session_id,
            "preset": preset.get("name", "document"),
            "mode": "document",
            "source": "document",
            "created": now_ts,
            "started": None,
            "finished": None,
            "exam_end": now_ts + exam_seconds,
            "end": now_ts + exam_seconds + grade_seconds,
            "duration_seconds": exam_seconds + grade_seconds,
            "exam_seconds": exam_seconds,
            "grade_seconds": grade_seconds,
            "status": "running",
            "items": [],
            "results": [],
            "media_dir": None,
            "document": document,
            "grade_notes": "",
            "settings": {
                "open_log": bool(preset.get("open_log", True)),
                "log_template": preset.get("log_template"),
                "dpi": int(preset.get("dpi", 120)),
                "preset": copy.deepcopy(preset),
            },
        }
    if source == "neetcode":
        problems = filter_problems(
            str(preset.get("min_difficulty", "Easy")), preset.get("pattern")
        )
        if not problems:
            raise ValueError("no NeetCode problems matched the preset filters")
        count = int(preset.get("count", 1))
        if preset.get("shuffle", True):
            chosen = rng.sample(problems, k=min(count, len(problems)))
        else:
            chosen = problems[:count]
        full = load_full_cache()
        items = [build_problem_item(problem, full) for problem in chosen]
    elif source == "anki":
        collection = config.get("collection")
        with AnkiCollection(collection) as anki:
            media_dir = str(anki.media_dir)
            cards = list(
                anki.iter_cards(
                    decks=preset.get("decks"),
                    include_tags=preset.get("tags_include"),
                    exclude_tags=preset.get("tags_exclude"),
                    due_only=bool(preset.get("due_only", False)),
                    include_new=bool(preset.get("include_new", True)),
                    dedupe_notes=bool(preset.get("dedupe_notes", True)),
                )
            )
            if not cards:
                raise ValueError("no Anki cards matched the preset filters")
            if preset.get("shuffle", True):
                rng.shuffle(cards)
            limit = preset.get("limit")
            if limit:
                cards = cards[: int(limit)]
            items = [anki.to_item(card) for card in cards]
    else:
        raise ValueError(f"unknown source: {source}")

    return {
        "id": session_id,
        "preset": preset.get("name", "custom"),
        "mode": mode,
        "source": source,
        "created": now_ts,
        "started": None,
        "finished": None,
        "end": now_ts + duration_min * 60,
        "duration_seconds": duration_min * 60,
        "status": "running",
        "items": items,
        "results": [],
        "media_dir": media_dir,
        "settings": {
            "editor": bool(preset.get("editor", mode == "problem")),
            "on_queue_end": preset.get("on_queue_end", "finish"),
            "shuffle": bool(preset.get("shuffle", True)),
            "preset": copy.deepcopy(preset),
        },
    }


def record_result(
    session: dict[str, Any],
    item: dict[str, Any],
    grade: int,
    elapsed: float,
    revealed: bool,
) -> None:
    session["results"].append(
        {
            "id": item["id"],
            "kind": item.get("kind", "anki"),
            "grade": int(grade),
            "elapsed": round(float(elapsed), 2),
            "revealed": bool(revealed),
            "at": time.time(),
        }
    )


def finish_session(
    session: dict[str, Any],
    status: str = "finished",
    reason: str | None = None,
) -> None:
    session["status"] = status
    session["finished"] = time.time()
    if reason:
        session["reason"] = reason


def score(session: dict[str, Any]) -> dict[str, Any]:
    results = session.get("results", [])
    items = session.get("items", [])
    mode = session.get("mode", "flash")
    if mode == "document":
        return {"mode": mode, "attempted": 0, "total": 0}
    if mode == "problem":
        grades = {1: 0, 2: 0, 3: 0}
        for result in results:
            grade = int(result.get("grade", 0))
            if grade in grades:
                grades[grade] += 1
        return {
            "mode": mode,
            "attempted": len(results),
            "total": len(items),
            "grades": grades,
            "solved": grades[3],
            "partial": grades[2],
            "failed": grades[1],
        }
    grades = {1: 0, 2: 0, 3: 0, 4: 0}
    for result in results:
        grade = int(result.get("grade", 0))
        if grade in grades:
            grades[grade] += 1
    attempted = sum(grades.values())
    correct = grades[3] + grades[4]
    return {
        "mode": mode,
        "attempted": attempted,
        "total": len(items),
        "grades": grades,
        "correct": correct,
        "accuracy": (correct / attempted) if attempted else 0.0,
        "completion": (attempted / len(items)) if items else 0.0,
    }


def summary_text(session: dict[str, Any]) -> str:
    data = score(session)
    started = session.get("started") or session.get("created")
    finished = session.get("finished") or time.time()
    elapsed = max(0.0, finished - started)
    if session.get("mode") == "document":
        document = session.get("document", {})
        lines = [
            f"focus-ops session: {session.get('preset')} ({session.get('id')})",
            f"status: {session.get('status')}",
            "mode: document",
            f"document: {document.get('source')} ({document.get('kind')}, {document.get('page_count')} pages)",
            f"exam: {fmt_duration(session.get('exam_seconds', 0))}  "
            f"grading: {fmt_duration(session.get('grade_seconds', 0))}",
            f"elapsed: {fmt_duration(elapsed)}",
        ]
        if session.get("reason"):
            lines.append(f"reason: {session['reason']}")
        if session.get("log_document"):
            lines.append(f"log: {session['log_document']}")
        return "\n".join(lines) + "\n"
    lines = [
        f"focus-ops session: {session.get('preset')} ({session.get('id')})",
        f"status: {session.get('status')}",
        f"mode: {session.get('mode')}  source: {session.get('source')}",
        f"elapsed: {fmt_duration(elapsed)}  planned: {fmt_duration(session.get('duration_seconds', 0))}",
        f"items: {data['attempted']}/{data['total']} attempted",
    ]
    if session.get("mode") == "problem":
        grades = data.get("grades", {})
        lines.append(
            f"self-grade: solved {grades.get(3, 0)}  partial {grades.get(2, 0)}  "
            f"failed {grades.get(1, 0)}"
        )
        for item in session.get("items", []):
            meta = item.get("meta", {})
            lines.append(
                f"problem: {meta.get('problem', item.get('id'))} "
                f"({meta.get('difficulty', '?')}, {meta.get('pattern', '?')})"
            )
            if meta.get("url"):
                lines.append(f"url: {meta['url']}")
    else:
        grades = data.get("grades", {})
        lines.append(
            f"grades: again {grades.get(1, 0)}  hard {grades.get(2, 0)}  "
            f"good {grades.get(3, 0)}  easy {grades.get(4, 0)}"
        )
        lines.append(
            f"accuracy (good+easy): {data.get('accuracy', 0) * 100:.1f}%  "
            f"completion: {data.get('completion', 0) * 100:.1f}%"
        )
        by_id = {item["id"]: item for item in session.get("items", [])}
        per_deck: dict[str, list[int]] = {}
        for result in session.get("results", []):
            item = by_id.get(result.get("id"))
            if not item:
                continue
            deck = str(item.get("deck", "?"))
            bucket = per_deck.setdefault(deck, [0, 0])
            bucket[0] += 1
            bucket[1] += int(result.get("grade", 0))
        for deck, (count, grade_sum) in sorted(per_deck.items()):
            average = (grade_sum / count) if count else 0
            lines.append(f"  {deck}: {count} cards, avg grade {average:.2f}")
    if session.get("reason"):
        lines.append(f"reason: {session['reason']}")
    return "\n".join(lines) + "\n"


def write_artifacts(session: dict[str, Any]) -> Path:
    work = session_work_dir(session["id"])
    if session.get("mode") == "document":
        notes_path = work / "grade_notes.txt"
        if notes_path.exists():
            file_notes = notes_path.read_text(encoding="utf-8", errors="replace")
            if file_notes.strip():
                session["grade_notes"] = file_notes
        if session.get("grade_notes") is None:
            session["grade_notes"] = ""
        if session.get("status") in {"finished", "expired"}:
            log = create_log_document(session, work)
            session["log_document"] = str(log)
    atomic_write_text(work / "summary.txt", summary_text(session))
    return work


def save_solution(session: dict[str, Any], item: dict[str, Any], text: str) -> Path | None:
    if not text.strip():
        return None
    work = session_work_dir(session["id"])
    meta = item.get("meta", {})
    name = slugify(str(meta.get("problem") or item.get("id") or "solution"))
    path = work / f"{name}.py"
    atomic_write_text(path, text)
    return path


def resolve_minutes(args: Any, preset: dict[str, Any]) -> float | None:
    if getattr(args, "duration", None):
        from .util import parse_duration

        return parse_duration(args.duration) / 60.0
    if getattr(args, "minutes", None):
        return float(args.minutes)
    return None
