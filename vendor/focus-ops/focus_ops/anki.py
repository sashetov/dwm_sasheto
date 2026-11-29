from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Iterator
from urllib.parse import quote

from .util import log, state_dir

CLOZE_RE = re.compile(r"\{\{c(\d+)::(.*?)(?:::(.*?))?\}\}", re.S)
MEDIA_RE = re.compile(r"\[sound:([^\]]+)\]", re.I)
FRONT_SIDE_RE = re.compile(r"\{\{FrontSide\}\}", re.I)


def _unicase(left: str, right: str) -> int:
    a = left.casefold()
    b = right.casefold()
    return (a > b) - (a < b)


def normalize_deck_name(name: str) -> str:
    return name.replace("\x1f", "::")


def find_collection(explicit: str | os.PathLike[str] | None = None) -> Path:
    if explicit:
        path = Path(explicit).expanduser()
        if path.is_dir():
            for candidate in ("collection.anki2", "collection.anki21"):
                if (path / candidate).exists():
                    return path / candidate
            raise FileNotFoundError(f"no Anki collection in {path}")
        if not path.exists():
            raise FileNotFoundError(f"Anki collection not found: {path}")
        return path

    env = os.environ.get("FOCUS_OPS_COLLECTION") or os.environ.get("ANKI_COLLECTION")
    if env:
        return find_collection(env)

    base = Path.home() / ".local" / "share" / "Anki2"
    candidates: list[Path] = []
    if base.exists():
        for child in base.iterdir():
            if not child.is_dir():
                continue
            for name in ("collection.anki2", "collection.anki21"):
                candidate = child / name
                if candidate.exists():
                    candidates.append(candidate)
    if not candidates:
        raise FileNotFoundError(
            "no Anki collection found; set collection in config or FOCUS_OPS_COLLECTION"
        )
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[0]


def _like_tag(tag: str) -> str:
    escaped = tag.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"% {escaped} %"


@dataclass
class Card:
    cid: int
    nid: int
    did: int
    ord: int
    queue: int
    due: int
    type: int
    mid: int
    tags: list[str]
    fields: list[str]
    deck: str
    notetype: str


@dataclass
class RenderedCard:
    prompt: str
    answer: str
    meta: dict[str, object] = field(default_factory=dict)


class AnkiCollection:
    def __init__(self, path: str | os.PathLike[str] | None = None) -> None:
        self.path = find_collection(path)
        self.media_dir = self.path.parent / "collection.media"
        self._tmpdir = Path(tempfile.mkdtemp(prefix="anki-", dir=str(state_dir())))
        self._snapshot = self._tmpdir / "collection.sqlite3"
        self._copy_consistent(self.path, self._snapshot)
        self.db = sqlite3.connect(self._snapshot)
        self.db.row_factory = sqlite3.Row
        self.db.create_collation("unicase", _unicase)
        self.db.execute("PRAGMA busy_timeout=5000")
        self._schema = self._detect_schema()
        self._decks: dict[int, str] = {}
        self._notetypes: dict[int, str] = {}
        self._field_names: dict[int, list[str]] = {}
        self._load_metadata()

    @staticmethod
    def _copy_consistent(source: Path, dest: Path) -> None:
        uri = f"file:{quote(str(source), safe='/:')}?mode=ro"
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                src = sqlite3.connect(uri, uri=True, timeout=10)
                try:
                    src.execute("PRAGMA busy_timeout=10000")
                    dst = sqlite3.connect(str(dest))
                    try:
                        src.backup(dst)
                        dst.commit()
                    finally:
                        dst.close()
                finally:
                    src.close()
                return
            except Exception as exc:
                last_error = exc
                time.sleep(0.4 * (attempt + 1))
        raise RuntimeError(f"could not snapshot Anki collection: {last_error}")

    def _detect_schema(self) -> str:
        names = {
            row[0]
            for row in self.db.execute(
                "select name from sqlite_master where type='table'"
            )
        }
        return "new" if "decks" in names else "legacy"

    def _load_metadata(self) -> None:
        if self._schema == "new":
            for row in self.db.execute("select id, name from decks"):
                self._decks[int(row["id"])] = normalize_deck_name(row["name"])
            for row in self.db.execute("select id, name from notetypes"):
                self._notetypes[int(row["id"])] = row["name"]
            for row in self.db.execute(
                "select ntid, ord, name from fields order by ntid, ord"
            ):
                self._field_names.setdefault(int(row["ntid"]), []).append(row["name"])
            return

        row = self.db.execute("select decks, models from col limit 1").fetchone()
        decks = json.loads(row["decks"] or "{}") if row else {}
        models = json.loads(row["models"] or "{}") if row else {}
        for key, value in decks.items():
            self._decks[int(key)] = normalize_deck_name(value.get("name", key))
        for key, value in models.items():
            mid = int(key)
            self._notetypes[mid] = value.get("name", key)
            self._field_names[mid] = [
                f.get("name", f"Field {i}") for i, f in enumerate(value.get("flds", []))
            ]

    @property
    def schema(self) -> str:
        return self._schema

    def close(self) -> None:
        try:
            self.db.close()
        finally:
            shutil.rmtree(self._tmpdir, ignore_errors=True)

    def __enter__(self) -> "AnkiCollection":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def decks(self) -> list[tuple[int, str]]:
        return sorted(self._decks.items(), key=lambda pair: pair[1])

    def card_counts(self) -> dict[int, int]:
        counts: dict[int, int] = {}
        for row in self.db.execute(
            "select did, count(*) as n from cards where queue >= 0 group by did"
        ):
            counts[int(row["did"])] = int(row["n"])
        return counts

    def tags(self) -> list[str]:
        names = {
            row[0]
            for row in self.db.execute(
                "select name from sqlite_master where type='table'"
            )
        }
        if "tags" in names:
            return sorted(row[0] for row in self.db.execute("select tag from tags"))
        found: set[str] = set()
        for row in self.db.execute("select tags from notes"):
            found.update(t for t in (row[0] or "").split() if t)
        return sorted(found)

    def resolve_decks(self, specs: Iterable[str] | None) -> list[int]:
        if not specs:
            return list(self._decks)
        wanted = [normalize_deck_name(s.strip()) for s in specs if s.strip()]
        resolved: list[int] = []
        missing: list[str] = []
        for spec in wanted:
            matches = [
                did
                for did, name in self._decks.items()
                if name == spec or name.startswith(spec + "::")
            ]
            if not matches:
                missing.append(spec)
            resolved.extend(matches)
        if missing:
            sample = ", ".join(name for _, name in self.decks()[:12])
            raise ValueError(
                f"unknown deck(s): {', '.join(missing)}; available include: {sample}"
            )
        return sorted(set(resolved))

    def _collection_day(self) -> int:
        row = self.db.execute("select crt from col limit 1").fetchone()
        crt = int(row[0]) if row else int(time.time())
        return max(0, int((time.time() - crt) // 86400))

    def iter_cards(
        self,
        decks: Iterable[str] | None = None,
        include_tags: Iterable[str] | None = None,
        exclude_tags: Iterable[str] | None = None,
        due_only: bool = False,
        include_new: bool = True,
        dedupe_notes: bool = True,
        limit: int | None = None,
    ) -> Iterator[Card]:
        deck_ids = self.resolve_decks(decks)
        if not deck_ids:
            return
        clauses = ["c.queue >= 0"]
        params: list[object] = []
        placeholders = ",".join("?" for _ in deck_ids)
        clauses.append(f"c.did in ({placeholders})")
        params.extend(deck_ids)
        for tag in include_tags or []:
            if tag.strip():
                clauses.append("(' ' || n.tags || ' ') like ? escape '\\'")
                params.append(_like_tag(tag.strip()))
        for tag in exclude_tags or []:
            if tag.strip():
                clauses.append("(' ' || n.tags || ' ') not like ? escape '\\'")
                params.append(_like_tag(tag.strip()))
        if due_only:
            clauses.append(
                "((c.type = 2 and c.due <= ?) or (c.type in (1,3) and c.due <= ?))"
            )
            params.extend([self._collection_day(), int(time.time())])
        elif not include_new:
            clauses.append("c.type != 0")
        sql = (
            "select c.id, c.nid, c.did, c.ord, c.queue, c.due, c.type, "
            "n.mid, n.tags, n.flds "
            "from cards c join notes n on n.id = c.nid "
            f"where {' and '.join(clauses)} order by c.id"
        )
        seen: set[int] = set()
        produced = 0
        for row in self.db.execute(sql, params):
            nid = int(row["nid"])
            if dedupe_notes and nid in seen:
                continue
            seen.add(nid)
            mid = int(row["mid"])
            yield Card(
                cid=int(row["id"]),
                nid=nid,
                did=int(row["did"]),
                ord=int(row["ord"]),
                queue=int(row["queue"]),
                due=int(row["due"]),
                type=int(row["type"]),
                mid=mid,
                tags=(row["tags"] or "").split(),
                fields=(row["flds"] or "").split("\x1f"),
                deck=self._decks.get(int(row["did"]), str(row["did"])),
                notetype=self._notetypes.get(mid, str(mid)),
            )
            produced += 1
            if limit and produced >= limit:
                return

    def render(self, card: Card) -> RenderedCard:
        names = self._field_names.get(card.mid) or ["Front", "Back"]
        values = list(card.fields) + [""] * max(0, len(names) - len(card.fields))
        by_name = {name.lower(): values[i] for i, name in enumerate(names)}
        name_set = {name.lower() for name in names}
        notetype_lower = card.notetype.lower()

        prompt = ""
        answer = ""

        if "cloze" in notetype_lower or name_set == {"text", "back extra"}:
            text = by_name.get("text", values[0] if values else "")
            extra = by_name.get("back extra", "") or by_name.get("highlight", "")
            prompt = _cloze_render(text, card.ord + 1, reveal=False)
            answer = _cloze_render(text, card.ord + 1, reveal=True)
            if extra:
                answer += "<hr>" + extra
        elif "image occlusion" in notetype_lower:
            prompt = by_name.get("occlusion", by_name.get("image", ""))
            header = by_name.get("header", "")
            extra = by_name.get("back extra", "")
            comments = by_name.get("comments", "")
            if header:
                prompt = header + prompt
            answer = by_name.get("image", prompt)
            tail = extra + comments
            if tail:
                answer += "<hr>" + tail
        elif "questionimage" in name_set and "answerimage" in name_set:
            prompt = by_name.get("questionimage", "")
            answer = by_name.get("answerimage", "")
        elif "question" in name_set and "answer" in name_set:
            prompt = by_name.get("question", "")
            answer = by_name.get("answer", "")
            if by_name.get("title"):
                answer = f"<div><b>{by_name['title']}</b></div>" + answer
            if by_name.get("author"):
                answer += f"<div><i>{by_name['author']}</i></div>"
        elif "front" in name_set and "back" in name_set:
            prompt = by_name.get("front", "")
            answer = by_name.get("back", "")
            if card.ord == 1 and "reversed" in notetype_lower:
                prompt, answer = answer, prompt
        else:
            prompt = values[0] if values else ""
            answer = values[1] if len(values) > 1 else ""

        prompt = _clean_field(prompt)
        answer = _clean_field(answer)
        if not answer.strip() and prompt.strip():
            answer = prompt
        return RenderedCard(
            prompt=prompt,
            answer=answer,
            meta={
                "deck": card.deck,
                "notetype": card.notetype,
                "tags": sorted(card.tags),
                "note_id": card.nid,
                "card_id": card.cid,
                "ord": card.ord,
            },
        )

    def to_item(self, card: Card) -> dict[str, object]:
        rendered = self.render(card)
        return {
            "id": f"anki:{card.cid}",
            "kind": "anki",
            "deck": card.deck,
            "notetype": card.notetype,
            "tags": sorted(card.tags),
            "prompt": rendered.prompt,
            "answer": rendered.answer,
            "meta": rendered.meta,
        }


def _clean_field(value: str) -> str:
    value = FRONT_SIDE_RE.sub("", value)
    value = MEDIA_RE.sub(lambda m: f"[audio: {m.group(1)}]", value)
    return value.strip()


def _cloze_render(text: str, target: int, reveal: bool) -> str:
    def replace(match: re.Match[str]) -> str:
        number = int(match.group(1))
        body = match.group(2)
        hint = match.group(3) or ""
        if reveal or number != target:
            return body
        return f"[{hint}]" if hint else "[...]"

    return CLOZE_RE.sub(replace, text)
