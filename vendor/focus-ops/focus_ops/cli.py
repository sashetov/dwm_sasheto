from __future__ import annotations

import argparse
import html
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import traceback
from pathlib import Path
from typing import Any

from . import x11
from .anki import AnkiCollection
from .document import open_log_document
from .neetcode import export_tsv, fetch_all, filter_problems, load_full_cache
from .render import strip_html
from .session import (
    build_session,
    clear_active,
    finish_session,
    get_preset,
    last_session,
    load_active,
    load_config,
    load_session,
    resolve_minutes,
    save_session,
    session_path,
    sessions_dir,
    summary_text,
    update_active,
    write_active,
    write_artifacts,
)
from .util import fmt_duration, log, parse_duration, tail, which


def _config_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config", help="path to focus-ops.toml")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="focus-ops",
        description="Locked, screen-awake Anki/NeetCode grilling sessions for X11.",
    )
    _config_arg(parser)
    sub = parser.add_subparsers(dest="command", required=True)

    decks = sub.add_parser("decks", help="list Anki decks and card counts")
    decks.add_argument("--json", action="store_true")

    tags = sub.add_parser("tags", help="list Anki tags")
    tags.add_argument("--json", action="store_true")
    tags.add_argument("--limit", type=int, default=0)

    presets = sub.add_parser("presets", help="show configured presets")
    presets.add_argument("--json", action="store_true")

    nc = sub.add_parser("neetcode", help="NeetCode 150 tools")
    nc_sub = nc.add_subparsers(dest="neetcode_command", required=True)
    nc_list = nc_sub.add_parser("list", help="list bundled NeetCode problems")
    nc_list.add_argument("--min-difficulty", default="Easy")
    nc_list.add_argument("--pattern")
    nc_list.add_argument("--json", action="store_true")
    nc_fetch = nc_sub.add_parser("fetch", help="cache statements and solutions offline")
    nc_fetch.add_argument("--sleep", type=float, default=0.2)
    nc_fetch.add_argument("--no-solutions", action="store_true")
    nc_fetch.add_argument("--refresh", action="store_true")
    nc_export = nc_sub.add_parser("export", help="write an Anki-importable TSV")
    nc_export.add_argument("--out", default="neetcode150.tsv")
    nc_export.add_argument("--no-solutions", action="store_true")

    run = sub.add_parser("run", help="start or resume a locked session")
    run.add_argument("--preset", default="study2h")
    run.add_argument("--source", choices=["anki", "neetcode"])
    run.add_argument("--mode", choices=["flash", "problem"])
    run.add_argument("--duration", help="e.g. 90m, 2h, 01:30:00")
    run.add_argument("--minutes", type=float)
    run.add_argument("--deck", action="append", default=[])
    run.add_argument("--tag", action="append", default=[])
    run.add_argument("--exclude-tag", action="append", default=[])
    run.add_argument("--limit", type=int)
    run.add_argument("--count", type=int)
    run.add_argument("--min-difficulty", choices=["Easy", "Medium", "Hard"])
    run.add_argument("--pattern")
    run.add_argument("--due-only", action="store_true")
    run.add_argument("--dry-run", action="store_true")
    run.add_argument("--verbose", action="store_true")
    run.add_argument("--no-inhibit", action="store_true")
    run.add_argument("--no-grab", action="store_true")
    run.add_argument("--reset", action="store_true", help="discard an active session")
    run.add_argument("--fail-locked", action="store_true")

    doc = sub.add_parser("document", help="run a timed exam/grading session from a document")
    doc.add_argument("file", nargs="?", help="PDF, SVG, DOC/DOCX/ODT, PPTX, image, HTML, or text")
    doc.add_argument("--file", dest="file_opt", help="document path (alternative to positional)")
    doc.add_argument("--exam", default="60m", help="exam duration, e.g. 60m, 30s, 1h")
    doc.add_argument("--grade", default="10m", help="locked grading duration, e.g. 10m, 30s")
    doc.add_argument("--dpi", type=int, default=120, help="PDF render DPI (default 120)")
    doc.add_argument("--log-template", help="optional .odt/.fodt template (placeholders supported)")
    doc.add_argument("--no-open-log", action="store_true")
    doc.add_argument("--dry-run", action="store_true")
    doc.add_argument("--no-inhibit", action="store_true")
    doc.add_argument("--no-grab", action="store_true")
    doc.add_argument("--reset", action="store_true")
    doc.add_argument("--fail-locked", action="store_true")
    doc.add_argument("--verbose", action="store_true")

    status = sub.add_parser("status", help="show the active session")
    status.add_argument("--json", action="store_true")

    abort = sub.add_parser("abort", help="emergency: end the active session")
    abort.add_argument("--force", action="store_true")

    repair = sub.add_parser("repair", help="restore display state after a crash")
    repair.add_argument("--force", action="store_true")

    report = sub.add_parser("report", help="print a session summary")
    report.add_argument("--id")
    report.add_argument("--last", action="store_true")

    sup = sub.add_parser("_supervise")
    sup.add_argument("--session-id", required=True)
    sup.add_argument("--config")
    sup.add_argument("--fail-locked", action="store_true")
    sup.add_argument("--no-grab", action="store_true")

    ui = sub.add_parser("_ui")
    ui.add_argument("--session-id", required=True)
    ui.add_argument("--config")
    ui.add_argument("--no-grab", action="store_true")
    ui.add_argument("--auto-close-ms", type=int)

    self_test = sub.add_parser("_selftest-ui")
    self_test.add_argument("--mode", choices=["flash", "problem"], default="flash")
    self_test.add_argument("--auto-close-ms", type=int, default=1500)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "decks":
        return cmd_decks(args)
    if args.command == "tags":
        return cmd_tags(args)
    if args.command == "presets":
        return cmd_presets(args)
    if args.command == "neetcode":
        return cmd_neetcode(args)
    if args.command == "run":
        return cmd_run(args)
    if args.command == "document":
        return cmd_document(args)
    if args.command == "status":
        return cmd_status(args)
    if args.command == "abort":
        return cmd_abort(args)
    if args.command == "repair":
        return cmd_repair(args)
    if args.command == "report":
        return cmd_report(args)
    if args.command == "_supervise":
        return cmd_supervise(args)
    if args.command == "_ui":
        return cmd_ui(args)
    if args.command == "_selftest-ui":
        return cmd_selftest_ui(args)
    parser.error(f"unknown command {args.command}")
    return 2


def cmd_decks(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    with AnkiCollection(config.get("collection")) as anki:
        counts = anki.card_counts()
        rows = [
            {"id": did, "name": name, "cards": counts.get(did, 0)}
            for did, name in anki.decks()
        ]
    if args.json:
        print(json.dumps(rows, indent=2))
        return 0
    width = max((len(row["name"]) for row in rows), default=10)
    for row in rows:
        active = "*" if row["cards"] else " "
        print(f"{active} {row['name']:<{width}}  {row['cards']:>5}")
    print(f"\ncollection: {anki.path if 'anki' in locals() else config.get('collection')}")
    return 0


def cmd_tags(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    with AnkiCollection(config.get("collection")) as anki:
        tags = anki.tags()
    if args.limit:
        tags = tags[: args.limit]
    if args.json:
        print(json.dumps(tags, indent=2))
    else:
        print("\n".join(tags))
    return 0


def cmd_presets(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    presets = config.get("presets", {})
    if args.json:
        print(json.dumps(presets, indent=2))
        return 0
    for name, preset in sorted(presets.items()):
        duration = preset.get("duration_min", "?")
        print(
            f"{name}: {duration} min  mode={preset.get('mode')}  "
            f"source={preset.get('source')}"
        )
        if preset.get("decks"):
            print("  decks: " + ", ".join(preset["decks"]))
    return 0


def cmd_neetcode(args: argparse.Namespace) -> int:
    if args.neetcode_command == "list":
        problems = filter_problems(args.min_difficulty, args.pattern)
        if args.json:
            print(
                json.dumps(
                    [
                        {
                            "problem": p.problem,
                            "pattern": p.pattern,
                            "difficulty": p.difficulty,
                            "url": p.url,
                        }
                        for p in problems
                    ],
                    indent=2,
                )
            )
            return 0
        for problem in problems:
            print(
                f"{problem.difficulty:<6}  {problem.pattern:<24}  "
                f"{problem.problem:<40}  {problem.url}"
            )
        print(f"\n{len(problems)} problems")
        return 0
    if args.neetcode_command == "fetch":
        cache = fetch_all(
            sleep_seconds=args.sleep,
            with_solutions=not args.no_solutions,
            refresh=args.refresh,
            progress=log,
        )
        missing = [key for key, value in cache.items() if not value.get("content")]
        print(
            f"cached {len(cache)} problems; {len(missing)} missing content "
            "(usually LeetCode Premium problems)",
            file=sys.stderr,
        )
        return 0
    if args.neetcode_command == "export":
        count = export_tsv(Path(args.out), with_solutions=not args.no_solutions)
        print(f"wrote {count} rows to {args.out}")
        return 0
    return 2


def _apply_overrides(preset: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    preset = dict(preset)
    if getattr(args, "source", None):
        preset["source"] = args.source
    if getattr(args, "mode", None):
        preset["mode"] = args.mode
    if getattr(args, "deck", None):
        preset["decks"] = list(args.deck)
        preset["source"] = "anki"
    if getattr(args, "tag", None):
        preset["tags_include"] = list(args.tag)
    if getattr(args, "exclude_tag", None):
        preset["tags_exclude"] = list(args.exclude_tag)
    if getattr(args, "limit", None) is not None:
        preset["limit"] = args.limit
    if getattr(args, "count", None) is not None:
        preset["count"] = args.count
    if getattr(args, "min_difficulty", None):
        preset["min_difficulty"] = args.min_difficulty
    if getattr(args, "pattern", None):
        preset["pattern"] = args.pattern
    if getattr(args, "due_only", False):
        preset["due_only"] = True
    return preset


def cmd_run(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    preset = _apply_overrides(get_preset(config, args.preset), args)
    minutes = resolve_minutes(args, preset)
    return _run_session(args, config, preset, minutes)


def cmd_document(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    document_path = args.file_opt or args.file
    if not document_path:
        log("focus-ops: document path required (positional or --file)")
        return 2
    try:
        exam_minutes = parse_duration(args.exam) / 60.0
        grade_minutes = parse_duration(args.grade) / 60.0
    except ValueError as exc:
        log(f"focus-ops: {exc}")
        return 2
    if exam_minutes <= 0:
        log("focus-ops: --exam must be greater than zero")
        return 2
    if grade_minutes < 0:
        log("focus-ops: --grade must not be negative")
        return 2
    preset = {
        "name": "document",
        "mode": "document",
        "source": "document",
        "document": document_path,
        "duration_min": exam_minutes,
        "grade_minutes": grade_minutes,
        "dpi": args.dpi,
        "open_log": not args.no_open_log,
        "log_template": args.log_template,
    }
    return _run_session(args, config, preset, minutes=None)


def _run_session(
    args: argparse.Namespace,
    config: dict[str, Any],
    preset: dict[str, Any],
    minutes: float | None,
) -> int:
    if not args.dry_run and not x11.display_available():
        log("focus-ops: DISPLAY is not set; this command needs an X11 session")
        return 2
    if getattr(args, "fail_locked", False):
        config.setdefault("lock", {})["fail_locked"] = True

    active = load_active()
    if active and not args.reset and not args.dry_run:
        supervisor = active.get("supervisor_pid")
        if supervisor and _pid_alive(int(supervisor)):
            print("a focus-ops session is already running; use status or abort --force")
            return 1
    session: dict[str, Any] | None = None
    if active and not args.reset:
        try:
            session = load_session(active["id"])
        except Exception:
            session = None
        if session and session.get("status") == "running":
            if time.time() < float(session.get("end", 0)):
                print(f"resuming {session['id']}")
            else:
                finish_session(session, "expired", "time_elapsed")
                write_artifacts(session)
                save_session(session)
                clear_active()
                session = None
        else:
            session = None
    if args.reset and not args.dry_run:
        _end_active("reset", force=True)

    if session is None:
        try:
            session = build_session(preset, config, minutes=minutes)
        except Exception as exc:
            log(f"focus-ops: {exc}")
            return 1

    if args.dry_run:
        _print_plan(session, bool(getattr(args, "verbose", False)))
        return 0

    save_session(session)

    if not shutil.which("xset"):
        log("focus-ops: xset missing; cannot keep the display awake")
        return 2

    write_active(
        {
            "id": session["id"],
            "end": session["end"],
            "status": session.get("status"),
            "preset": session.get("preset"),
        }
    )

    env = os.environ.copy()
    env["FOCUS_OPS_INHIBITED"] = "1"
    child = [
        sys.executable,
        "-m",
        "focus_ops",
        "_supervise",
        "--session-id",
        session["id"],
    ]
    if args.config:
        child.extend(["--config", str(Path(args.config).expanduser().resolve())])
    if config.get("lock", {}).get("fail_locked"):
        child.append("--fail-locked")
    if getattr(args, "no_grab", False):
        child.append("--no-grab")

    inhibit = config.get("lock", {}).get("inhibit", True) and not getattr(args, "no_inhibit", False)
    command = x11.inhibitor_command(
        child,
        f"focus-ops session {session['preset']} until {fmt_duration(session['duration_seconds'])}",
    )
    if inhibit and command:
        try:
            os.execvpe(command[0], command, env)
        except OSError as exc:
            log(f"focus-ops: could not start systemd-inhibit ({exc}); continuing")
    return cmd_supervise(
        argparse.Namespace(
            session_id=session["id"],
            config=args.config,
            fail_locked=bool(config.get("lock", {}).get("fail_locked")),
            no_grab=bool(getattr(args, "no_grab", False)),
        )
    )


def _print_plan(session: dict[str, Any], verbose: bool) -> None:
    print(
        f"session {session['id']}  preset={session['preset']}  "
        f"mode={session['mode']}  duration={fmt_duration(session['duration_seconds'])}"
    )
    if session.get("mode") == "document":
        document = session.get("document", {})
        print(
            f"document: {document.get('source')} "
            f"({document.get('kind')}, {document.get('page_count')} pages)"
        )
        print(
            f"exam: {fmt_duration(session.get('exam_seconds', 0))}  "
            f"grading: {fmt_duration(session.get('grade_seconds', 0))}"
        )
        return
    items = session.get("items", [])
    print(f"items: {len(items)}")
    shown = items if verbose else items[:12]
    for item in shown:
        meta = item.get("meta", {})
        prompt = strip_html(str(item.get("prompt", "")))
        prompt = " ".join(prompt.split())[:110]
        extra = ""
        if meta.get("problem"):
            extra = f"  [{meta.get('difficulty')} / {meta.get('pattern')}]"
        print(f"  - {item.get('id')}{extra}  {prompt}")
    if not verbose and len(items) > len(shown):
        print(f"  ... {len(items) - len(shown)} more")


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except Exception:
        return False


def _end_active(reason: str, force: bool = False) -> None:
    active = load_active()
    if not active:
        return
    session = None
    try:
        session = load_session(active["id"])
    except Exception:
        session = None
    if session and session.get("status") == "running":
        finish_session(session, "aborted", reason)
        save_session(session)
        write_artifacts(session)
    supervisor = active.get("supervisor_pid")
    ui_pid = active.get("ui_pid")
    for pid in (ui_pid, supervisor):
        if not pid:
            continue
        try:
            os.kill(int(pid), signal.SIGTERM)
        except ProcessLookupError:
            pass
        except Exception:
            pass
    time.sleep(0.4)
    _restore_if_stale(active)
    clear_active()


def _maybe_open_log(session: dict[str, Any]) -> None:
    if session.get("mode") != "document":
        return
    if session.get("status") not in {"finished", "expired"}:
        return
    if not session.get("settings", {}).get("open_log", True):
        print(f"log ready: {session.get('log_document')}", file=sys.stderr)
        return
    path = session.get("log_document")
    if not path:
        return
    opener = open_log_document(path)
    if opener:
        print(f"opened log: {path} ({opener})", file=sys.stderr)
    else:
        print(f"log ready (no opener found): {path}", file=sys.stderr)


def _restore_if_stale(active: dict[str, Any]) -> None:
    supervisor = active.get("supervisor_pid")
    alive = False
    if supervisor:
        try:
            os.kill(int(supervisor), 0)
            alive = True
        except Exception:
            alive = False
    if alive:
        return
    x11.restore_xset(active.get("xset_state"))
    previous = active.get("dunst_paused_before")
    if previous is not None:
        x11.set_dunst_paused(bool(previous))


def cmd_supervise(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    config.setdefault("lock", {})["fail_locked"] = bool(
        getattr(args, "fail_locked", False)
        or config.get("lock", {}).get("fail_locked")
    )
    session = load_session(args.session_id)
    if session.get("status") != "running":
        print(summary_text(session))
        return 0

    xset_state = x11.save_xset()
    previous_dunst = x11.dunst_paused()
    update_active(
        supervisor_pid=os.getpid(),
        xset_state=xset_state,
        dunst_paused_before=previous_dunst,
    )
    if config.get("lock", {}).get("pause_dunst", True) and previous_dunst is False:
        x11.set_dunst_paused(True)
    x11.apply_focus_xset()

    stop_requested = False
    child: subprocess.Popen[bytes] | None = None

    def request_stop(_signum: int, _frame: Any) -> None:
        nonlocal stop_requested
        stop_requested = True
        if child is not None and child.poll() is None:
            try:
                child.terminate()
            except Exception:
                pass

    old_term = signal.signal(signal.SIGTERM, request_stop)
    old_int = signal.signal(signal.SIGINT, request_stop)
    try:
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
    except Exception:
        pass

    crashes: list[float] = []
    grace = float(config.get("lock", {}).get("post_time_grace_seconds", 60))
    try:
        while not stop_requested:
            session = load_session(args.session_id)
            if session.get("status") != "running":
                break
            if time.time() >= float(session.get("end", 0)):
                finish_session(session, "expired", "time_elapsed")
                save_session(session)
                write_artifacts(session)
                break
            child_cmd = [
                sys.executable,
                "-m",
                "focus_ops",
                "_ui",
                "--session-id",
                args.session_id,
            ]
            if args.config:
                child_cmd.extend(["--config", args.config])
            if getattr(args, "no_grab", False):
                child_cmd.append("--no-grab")
            env = os.environ.copy()
            env["FOCUS_OPS_UI"] = "1"
            try:
                child = subprocess.Popen(child_cmd, env=env)
            except Exception as exc:
                log(f"focus-ops: could not launch UI: {exc}")
                time.sleep(1.0)
                continue
            update_active(ui_pid=child.pid)
            last_reload = time.time()
            while child.poll() is None and not stop_requested:
                time.sleep(0.5)
                if time.time() - last_reload < 5:
                    continue
                last_reload = time.time()
                current = load_session(args.session_id)
                hard_deadline = float(current.get("end", 0)) + grace + 120
                if time.time() > hard_deadline:
                    log("focus-ops: session exceeded its hard deadline; unlocking")
                    try:
                        child.terminate()
                    except Exception:
                        pass
                    try:
                        child.wait(timeout=3)
                    except Exception:
                        try:
                            child.kill()
                        except Exception:
                            pass
                    finish_session(current, "expired", "hard_deadline")
                    save_session(current)
                    write_artifacts(current)
                    break
            if stop_requested:
                try:
                    child.terminate()
                except Exception:
                    pass
                try:
                    child.wait(timeout=3)
                except Exception:
                    try:
                        child.kill()
                    except Exception:
                        pass
                break
            code = child.returncode
            session = load_session(args.session_id)
            if session.get("status") != "running":
                break
            if time.time() >= float(session.get("end", 0)):
                finish_session(session, "expired", "time_elapsed")
                save_session(session)
                write_artifacts(session)
                break
            crashes.append(time.time())
            crashes = [t for t in crashes if time.time() - t < 120]
            if len(crashes) >= 5:
                log("focus-ops: UI crashed repeatedly; locking the session")
                x11.lock_session()
                finish_session(session, "aborted", "ui_crashed")
                save_session(session)
                write_artifacts(session)
                break
            log(f"focus-ops: UI exited ({code}); restarting")
            time.sleep(0.4)
    finally:
        signal.signal(signal.SIGTERM, old_term)
        signal.signal(signal.SIGINT, old_int)
        if child is not None and child.poll() is None and stop_requested:
            try:
                child.terminate()
            except Exception:
                pass
        x11.restore_xset(xset_state)
        if previous_dunst is not None:
            x11.set_dunst_paused(bool(previous_dunst))
        session = load_session(args.session_id)
        if session.get("status") != "running":
            clear_active()
        print(summary_text(session), file=sys.stderr)
        work = write_artifacts(session)
        print(f"session log: {work / 'summary.txt'}", file=sys.stderr)
        _maybe_open_log(session)
    return 0


def cmd_ui(args: argparse.Namespace) -> int:
    from .ui import run_ui

    config = load_config(args.config)
    session = load_session(args.session_id)
    if session.get("status") != "running":
        return 0
    return run_ui(
        session,
        config,
        grab=not args.no_grab,
        auto_close_ms=args.auto_close_ms,
    )


def cmd_status(args: argparse.Namespace) -> int:
    active = load_active()
    if not active:
        print("no active session")
        return 1
    try:
        session = load_session(active["id"])
    except Exception:
        print(json.dumps(active, indent=2) if args.json else "active session is unreadable")
        return 1
    remaining = max(0.0, float(session.get("end", 0)) - time.time())
    if args.json:
        print(json.dumps({**session, "remaining": remaining}, indent=2))
    else:
        print(
            f"{session['id']}  {session.get('preset')}  {session.get('status')}  "
            f"remaining {fmt_duration(remaining)}  items {len(session.get('items', []))}"
        )
        print(f"log: {session_path(session['id'])}")
    return 0


def cmd_abort(args: argparse.Namespace) -> int:
    if not load_active():
        print("no active session")
        return 1
    if not args.force:
        print("refusing to abort without --force (this is the emergency exit)")
        return 2
    _end_active("manual_abort", force=True)
    print("session ended")
    return 0


def cmd_repair(args: argparse.Namespace) -> int:
    active = load_active()
    if not active:
        print("no active session to repair")
        return 1
    if not args.force:
        print("refusing to repair without --force")
        return 2
    _restore_if_stale(active)
    clear_active()
    print("display state restored; active session cleared")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    session = None
    if args.id:
        session = load_session(args.id)
    else:
        session = last_session()
    if not session:
        print("no sessions found")
        return 1
    print(summary_text(session))
    work = sessions_dir() / session["id"] / "summary.txt"
    if work.exists():
        print(f"log: {work}")
    return 0


def cmd_selftest_ui(args: argparse.Namespace) -> int:
    from .ui import run_ui

    session_id = f"selftest-{os.getpid()}"
    now = time.time()
    if args.mode == "problem":
        item = {
            "id": "selftest:problem",
            "kind": "neetcode",
            "deck": "NeetCode 150",
            "notetype": "Problem",
            "tags": ["selftest"],
            "prompt": "<h2>Group Anagrams</h2><p>Given an array of strings, group the anagrams.</p>",
            "answer": "<h3>Reference</h3><pre>print('ok')</pre>",
            "meta": {
                "problem": "Group Anagrams",
                "pattern": "Arrays & Hashing",
                "difficulty": "Medium",
                "url": "https://leetcode.com/problems/group-anagrams/",
                "starter": "class Solution:\n    def groupAnagrams(self, strs):\n        pass\n",
            },
        }
    else:
        item = {
            "id": "selftest:flash",
            "kind": "anki",
            "deck": "Selftest",
            "notetype": "Basic",
            "tags": ["selftest"],
            "prompt": "<h2>Question</h2><p>What is <b>$x^2$</b> if x=3?</p>",
            "answer": "<p><b>9</b></p>",
            "meta": {},
        }
    session = {
        "id": session_id,
        "preset": "selftest",
        "mode": args.mode,
        "source": "selftest",
        "created": now,
        "started": now,
        "finished": None,
        "end": now + 3600,
        "duration_seconds": 3600,
        "status": "running",
        "items": [item],
        "results": [],
        "media_dir": None,
        "settings": {},
    }
    try:
        return run_ui(
            session,
            load_config(None),
            grab=False,
            auto_close_ms=args.auto_close_ms,
        )
    finally:
        for path in (session_path(session_id),):
            try:
                path.unlink()
            except Exception:
                pass
        work = sessions_dir() / session_id
        if work.exists():
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
