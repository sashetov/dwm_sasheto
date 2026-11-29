from __future__ import annotations

import html
import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .util import atomic_write_json, cache_dir, read_json

DATA_FILE = Path(__file__).with_name("neetcode150.json")
GRAPHQL_URL = "https://leetcode.com/graphql"
SOLUTION_BASE = "https://raw.githubusercontent.com/neetcode-gh/leetcode/main"
DIFFICULTY_ORDER = {"Easy": 0, "Medium": 1, "Hard": 2}

QUERY = """
query focusOpsQuestion($slug: String!) {
  question(titleSlug: $slug) {
    questionId
    title
    difficulty
    isPaidOnly
    content
    metaData
    topicTags { name }
    codeSnippets { lang langSlug code }
  }
}
""".strip()


@dataclass
class Problem:
    problem: str
    pattern: str
    difficulty: str
    link: str
    code: str
    url: str
    video: str | None = None

    @property
    def slug(self) -> str:
        return self.url.rstrip("/").split("/")[-1]

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> "Problem":
        return cls(
            problem=row["problem"],
            pattern=row["pattern"],
            difficulty=row["difficulty"],
            link=row["link"],
            code=row["code"],
            url=row["url"],
            video=row.get("video"),
        )


def load_problems() -> list[Problem]:
    return [Problem.from_dict(row) for row in read_json(DATA_FILE)]


def min_difficulty(value: str) -> int:
    try:
        return DIFFICULTY_ORDER[value.strip().capitalize()]
    except KeyError as exc:
        raise ValueError(f"difficulty must be Easy, Medium, or Hard: {value!r}") from exc


def filter_problems(
    minimum: str = "Easy", pattern: str | None = None
) -> list[Problem]:
    floor = min_difficulty(minimum)
    result = [
        problem
        for problem in load_problems()
        if DIFFICULTY_ORDER.get(problem.difficulty, -1) >= floor
    ]
    if pattern:
        needle = pattern.casefold()
        result = [p for p in result if needle in p.pattern.casefold()]
    return result


def full_cache_path() -> Path:
    return cache_dir() / "neetcode150_full.json"


def load_full_cache() -> dict[str, dict[str, Any]]:
    path = full_cache_path()
    if not path.exists():
        return {}
    try:
        data = read_json(path)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _request_json(url: str, payload: dict[str, Any] | None, headers: dict[str, str]) -> Any:
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(url, data=body, headers=headers)
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def _request_text(url: str) -> str | None:
    request = urllib.request.Request(url, headers={"User-Agent": "focus-ops/0.1"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise


def fetch_all(
    sleep_seconds: float = 0.2,
    with_solutions: bool = True,
    refresh: bool = False,
    progress: Callable[[str], None] | None = None,
) -> dict[str, dict[str, Any]]:
    cache = {} if refresh else load_full_cache()
    problems = load_problems()
    for index, problem in enumerate(problems, start=1):
        if problem.code in cache and cache[problem.code].get("content"):
            continue
        note = progress or (lambda _: None)
        note(f"[{index}/{len(problems)}] {problem.problem}")
        headers = {
            "Content-Type": "application/json",
            "Referer": f"https://leetcode.com/problems/{problem.slug}/",
            "User-Agent": "Mozilla/5.0 focus-ops/0.1",
        }
        entry: dict[str, Any] = {
            "code": problem.code,
            "slug": problem.slug,
            "fetched": int(time.time()),
            "content": None,
            "snippets": {},
            "tags": [],
            "solution": None,
            "error": None,
        }
        try:
            data = _request_json(
                GRAPHQL_URL, {"query": QUERY, "variables": {"slug": problem.slug}}, headers
            )
            question = (data.get("data") or {}).get("question")
            if not question:
                entry["error"] = "no question in response"
            else:
                entry["content"] = question.get("content")
                entry["tags"] = [
                    tag.get("name", "")
                    for tag in (question.get("topicTags") or [])
                    if tag.get("name")
                ]
                entry["snippets"] = {
                    snippet["langSlug"]: snippet["code"]
                    for snippet in (question.get("codeSnippets") or [])
                    if snippet.get("langSlug")
                }
                entry["difficulty"] = question.get("difficulty")
        except Exception as exc:
            entry["error"] = f"{type(exc).__name__}: {exc}"

        if with_solutions and not entry.get("solution"):
            for folder in ("python", "python3"):
                url = f"{SOLUTION_BASE}/{folder}/{problem.code}.py"
                try:
                    text = _request_text(url)
                except Exception:
                    text = None
                if text:
                    entry["solution"] = text
                    break

        cache[problem.code] = entry
        atomic_write_json(full_cache_path(), cache)
        time.sleep(max(0.0, sleep_seconds))
    atomic_write_json(full_cache_path(), cache)
    return cache


def build_problem_item(
    problem: Problem, full: dict[str, dict[str, Any]] | None = None
) -> dict[str, object]:
    entry = (full or {}).get(problem.code) or {}
    content = entry.get("content") or ""
    solution = entry.get("solution") or ""
    snippets = entry.get("snippets") or {}
    starter = snippets.get("python3") or snippets.get("python") or ""

    header = (
        f"<div class='meta'>{html.escape(problem.pattern)} &middot; "
        f"{html.escape(problem.difficulty)} &middot; "
        f"<a href='{html.escape(problem.url)}'>{html.escape(problem.url)}</a></div>"
    )
    if content:
        prompt = f"<h2>{html.escape(problem.problem)}</h2>{header}{content}"
    else:
        prompt = (
            f"<h2>{html.escape(problem.problem)}</h2>{header}"
            "<p><i>No cached statement. Run <code>focus-ops neetcode fetch</code> "
            "to embed statements and reference solutions offline.</i></p>"
        )

    if solution:
        answer = (
            "<h3>Reference solution (Python)</h3>"
            f"<pre>{html.escape(solution)}</pre>"
        )
    else:
        answer = (
            "<h3>Reference</h3><p><i>No cached solution. "
            "Run <code>focus-ops neetcode fetch --with-solutions</code>.</i></p>"
        )

    return {
        "id": f"neetcode:{problem.code}",
        "kind": "neetcode",
        "deck": "NeetCode 150",
        "notetype": "Problem",
        "tags": ["neetcode150", "leetcode", f"difficulty::{problem.difficulty.lower()}"],
        "prompt": prompt,
        "answer": answer,
        "meta": {
            "problem": problem.problem,
            "pattern": problem.pattern,
            "difficulty": problem.difficulty,
            "url": problem.url,
            "code": problem.code,
            "starter": starter,
            "has_content": bool(content),
            "has_solution": bool(solution),
        },
    }


def export_tsv(path: Path, with_solutions: bool = True) -> int:
    full = load_full_cache()
    problems = load_problems()
    rows: list[list[str]] = []
    for problem in problems:
        entry = full.get(problem.code) or {}
        content = entry.get("content") or (
            f"<p>Recall <b>{html.escape(problem.problem)}</b> "
            f"({html.escape(problem.difficulty)}, {html.escape(problem.pattern)}).</p>"
        )
        solution = ""
        if with_solutions:
            raw = entry.get("solution") or ""
            solution = f"<pre>{html.escape(raw)}</pre>" if raw else ""
        tags = "neetcode150 leetcode " + f"difficulty::{problem.difficulty.lower()}"
        if problem.difficulty in {"Medium", "Hard"}:
            tags += " difficulty::medium_or_hard"
        rows.append(
            [
                problem.problem,
                problem.pattern,
                problem.difficulty,
                content,
                solution,
                problem.url,
                tags,
            ]
        )

    def cell(value: str) -> str:
        return value.replace("\t", " ").replace("\r", " ").replace("\n", "<br>")

    lines = [
        "#separator:tab",
        "#html:true",
        "#tags column:7",
        "\t".join(
            ["Problem", "Pattern", "Difficulty", "Prompt", "Reference", "URL", "Tags"]
        ),
    ]
    lines.extend("\t".join(cell(value) for value in row) for row in rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(rows)
