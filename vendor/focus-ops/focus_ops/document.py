from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from .util import atomic_write_json, read_json

PDF_SUFFIXES = {".pdf"}
SVG_SUFFIXES = {".svg"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
TEXT_SUFFIXES = {".txt", ".md", ".markdown"}
OFFICE_SUFFIXES = {
    ".doc",
    ".docx",
    ".odt",
    ".rtf",
    ".ppt",
    ".pptx",
    ".odp",
    ".xls",
    ".xlsx",
    ".ods",
    ".html",
    ".htm",
}
MANIFEST = "document.json"


class DocumentError(RuntimeError):
    pass


@dataclass
class PreparedDocument:
    source: Path
    kind: str
    pages: list[Path]
    page_count: int
    width: int | None = None
    height: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": str(self.source),
            "kind": self.kind,
            "pages": [str(page) for page in self.pages],
            "page_count": self.page_count,
            "width": self.width,
            "height": self.height,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PreparedDocument":
        pages = [Path(page) for page in data.get("pages", [])]
        return cls(
            source=Path(data["source"]),
            kind=data.get("kind", "file"),
            pages=pages,
            page_count=int(data.get("page_count", len(pages))),
            width=data.get("width"),
            height=data.get("height"),
        )


def _run(command: list[str], timeout: float = 180.0) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise DocumentError(f"missing tool: {command[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise DocumentError(f"timed out running {command[0]}") from exc


def _need(tool: str, hint: str) -> str:
    path = shutil.which(tool)
    if not path:
        raise DocumentError(f"needed tool not found: {tool} ({hint})")
    return path


def _sort_pages(paths: list[Path]) -> list[Path]:
    def key(path: Path) -> tuple[int, str]:
        numbers = re.findall(r"\d+", path.stem)
        return (int(numbers[-1]) if numbers else 0, path.name)

    return sorted(paths, key=key)


def _pdf_to_pages(pdf: Path, pages_dir: Path, dpi: int) -> list[Path]:
    pages_dir.mkdir(parents=True, exist_ok=True)
    for old in pages_dir.glob("*.png"):
        old.unlink()
    prefix = pages_dir / "page"
    tool = shutil.which("pdftoppm")
    if tool:
        result = _run([tool, "-png", "-r", str(dpi), str(pdf), str(prefix)])
    else:
        tool = _need("pdftocairo", "install poppler-utils")
        result = _run([tool, "-png", "-r", str(dpi), str(pdf), str(prefix)])
    pages = _sort_pages(list(pages_dir.glob("*.png")))
    if not pages:
        detail = (result.stderr or result.stdout or "").strip()
        raise DocumentError(f"PDF conversion produced no pages: {detail}")
    return pages


def _soffice_convert(source: Path, outdir: Path, work_dir: Path) -> Path:
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        raise DocumentError("LibreOffice not found (install libreoffice-writer)")
    outdir.mkdir(parents=True, exist_ok=True)
    profile = work_dir / "lo-profile"
    profile.mkdir(parents=True, exist_ok=True)
    command = [
        soffice,
        "--headless",
        "--nologo",
        "--norestore",
        "--nolockcheck",
        f"-env:UserInstallation={profile.resolve().as_uri()}",
        "--convert-to",
        "pdf",
        "--outdir",
        str(outdir),
        str(source),
    ]
    result = _run(command, timeout=240.0)
    candidates = sorted(outdir.glob("*.pdf"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not candidates:
        detail = (result.stderr or result.stdout or "").strip()
        raise DocumentError(f"LibreOffice conversion failed: {detail}")
    return candidates[0]


def _svg_to_page(source: Path, target: Path) -> Path:
    rsvg = shutil.which("rsvg-convert")
    if rsvg:
        result = _run([rsvg, "-w", "1800", "-o", str(target), str(source)])
        if target.exists():
            return target
    if target.exists():
        target.unlink()
    inkscape = shutil.which("inkscape")
    if inkscape:
        result = _run(
            [
                inkscape,
                "--export-type=png",
                f"--export-filename={target}",
                "--export-width=1800",
                str(source),
            ]
        )
        if target.exists():
            return target
    magick = shutil.which("magick") or shutil.which("convert")
    if magick:
        result = _run(
            [magick, "-background", "white", "-density", "150", str(source), str(target)]
        )
        if target.exists():
            return target
    raise DocumentError("SVG conversion failed (install librsvg2-bin, inkscape, or ImageMagick)")


def _image_dimensions(path: Path) -> tuple[int | None, int | None]:
    try:
        from PIL import Image

        with Image.open(path) as image:
            return image.width, image.height
    except Exception:
        return None, None


def prepare_document(
    path: str | os.PathLike[str], work_dir: str | os.PathLike[str], dpi: int = 120
) -> PreparedDocument:
    source = Path(path).expanduser().resolve()
    if not source.exists() or not source.is_file():
        raise DocumentError(f"document not found: {source}")
    work = Path(work_dir).resolve()
    work.mkdir(parents=True, exist_ok=True)
    manifest_path = work / MANIFEST
    stat = source.stat()
    if manifest_path.exists():
        try:
            data = read_json(manifest_path)
            if (
                data.get("source") == str(source)
                and int(data.get("mtime", -1)) == int(stat.st_mtime)
                and int(data.get("size", -1)) == int(stat.st_size)
                and data.get("dpi") == dpi
            ):
                doc = PreparedDocument.from_dict(data)
                if doc.pages and all(page.exists() for page in doc.pages):
                    return doc
        except Exception:
            pass

    suffix = source.suffix.lower()
    pages_dir = work / "pages"
    pages: list[Path] = []
    if suffix in PDF_SUFFIXES:
        kind = "pdf"
        pages = _pdf_to_pages(source, pages_dir, dpi)
    elif suffix in SVG_SUFFIXES:
        kind = "svg"
        pages_dir.mkdir(parents=True, exist_ok=True)
        target = pages_dir / "page-001.png"
        pages = [_svg_to_page(source, target)]
    elif suffix in IMAGE_SUFFIXES:
        kind = "image"
        pages_dir.mkdir(parents=True, exist_ok=True)
        target = pages_dir / f"page-001{suffix}"
        shutil.copy2(source, target)
        pages = [target]
    elif suffix in TEXT_SUFFIXES:
        kind = "text"
        converted = work / "converted"
        if suffix in {".md", ".markdown"} and shutil.which("pandoc"):
            html_path = converted / f"{source.stem}.html"
            converted.mkdir(parents=True, exist_ok=True)
            pandoc = shutil.which("pandoc")
            _run([pandoc, "-f", "markdown", "-t", "html", "-o", str(html_path), str(source)])
            pdf = _soffice_convert(html_path, converted, work)
        else:
            if suffix == ".md":
                text = source.read_text(encoding="utf-8", errors="replace")
            else:
                text = source.read_text(encoding="utf-8", errors="replace")
            html_path = converted / f"{source.stem}.html"
            converted.mkdir(parents=True, exist_ok=True)
            html_path.write_text(
                "<!doctype html><meta charset='utf-8'><pre>"
                + escape(text)
                + "</pre>",
                encoding="utf-8",
            )
            pdf = _soffice_convert(html_path, converted, work)
        pages = _pdf_to_pages(pdf, pages_dir, dpi)
    elif suffix in OFFICE_SUFFIXES:
        kind = "office"
        converted = work / "converted"
        pdf = _soffice_convert(source, converted, work)
        pages = _pdf_to_pages(pdf, pages_dir, dpi)
    else:
        kind = "file"
        converted = work / "converted"
        try:
            pdf = _soffice_convert(source, converted, work)
            pages = _pdf_to_pages(pdf, pages_dir, dpi)
        except DocumentError as exc:
            raise DocumentError(
                f"unsupported document type {suffix or '(none)'}: {exc}"
            ) from exc

    if not pages:
        raise DocumentError("no pages produced")
    width, height = _image_dimensions(pages[0])
    document = PreparedDocument(
        source=source,
        kind=kind,
        pages=pages,
        page_count=len(pages),
        width=width,
        height=height,
    )
    atomic_write_json(
        manifest_path,
        {
            "source": str(source),
            "mtime": int(stat.st_mtime),
            "size": int(stat.st_size),
            "dpi": dpi,
            "kind": kind,
            "pages": [str(page) for page in pages],
            "page_count": len(pages),
            "width": width,
            "height": height,
            "prepared": int(time.time()),
        },
    )
    return document


ODT_CONTENT = """<?xml version="1.0" encoding="UTF-8"?>
<office:document-content
 xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
 xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"
 xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0"
 xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0"
 xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0"
 office:version="1.3">
 <office:automatic-styles>
  <style:style style:name="Table1" style:family="table">
   <style:table-properties table:border-model="collapsing" fo:margin-top="0.1in" fo:margin-bottom="0.1in"/>
  </style:style>
  <style:style style:name="Cell1" style:family="table-cell">
   <style:table-cell-properties fo:border="0.5pt solid #000000" fo:padding="0.06in" fo:background-color="#f2f2f2"/>
  </style:style>
  <style:style style:name="Cell2" style:family="table-cell">
   <style:table-cell-properties fo:border="0.5pt solid #000000" fo:padding="0.06in"/>
  </style:style>
 </office:automatic-styles>
 <office:body><office:text>
  <text:h text:outline-level="1">Quiz / Exam Log</text:h>
  <table:table table:name="Metadata" table:style-name="Table1">
   <table:table-column table:number-columns-repeated="2"/>
   <table:table-row><table:table-cell table:style-name="Cell1"><text:p>Date</text:p></table:table-cell><table:table-cell table:style-name="Cell2"><text:p>__DATE__</text:p></table:table-cell></table:table-row>
   <table:table-row><table:table-cell table:style-name="Cell1"><text:p>Document</text:p></table:table-cell><table:table-cell table:style-name="Cell2"><text:p>__SOURCE__</text:p></table:table-cell></table:table-row>
   <table:table-row><table:table-cell table:style-name="Cell1"><text:p>Exam</text:p></table:table-cell><table:table-cell table:style-name="Cell2"><text:p>__EXAM_MINUTES__ minutes</text:p></table:table-cell></table:table-row>
   <table:table-row><table:table-cell table:style-name="Cell1"><text:p>Grading</text:p></table:table-cell><table:table-cell table:style-name="Cell2"><text:p>__GRADE_MINUTES__ minutes</text:p></table:table-cell></table:table-row>
   <table:table-row><table:table-cell table:style-name="Cell1"><text:p>Session</text:p></table:table-cell><table:table-cell table:style-name="Cell2"><text:p>__SESSION_ID__</text:p></table:table-cell></table:table-row>
  </table:table>
  <text:h text:outline-level="2">Grade assessment</text:h>
  <text:p>__GRADE_NOTES__</text:p>
  <text:h text:outline-level="2">Error log</text:h>
  <text:p><text:span text:style-name="Muted">What went wrong? Missing concepts, mistakes, and what to fix next time.</text:span></text:p>
  <text:p>&#160;</text:p>
  <text:h text:outline-level="2">Success log</text:h>
  <text:p><text:span text:style-name="Muted">What worked? Patterns recognized, wins, and what to keep doing.</text:span></text:p>
  <text:p>&#160;</text:p>
 </office:text></office:body>
</office:document-content>
"""

ODT_STYLES = """<?xml version="1.0" encoding="UTF-8"?>
<office:document-styles
 xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
 xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0"
 xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"
 xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0"
 office:version="1.3">
 <office:styles>
  <style:style style:name="Muted" style:family="text"><style:text-properties fo:color="#666666" fo:font-style="italic"/></style:style>
  <style:default-style style:family="paragraph"><style:paragraph-properties fo:margin-bottom="0.08in"/><style:text-properties fo:font-size="11pt"/></style:default-style>
 </office:styles>
 <office:automatic-styles/>
 <office:master-styles><style:master-page style:name="Standard"/></office:master-styles>
</office:document-styles>
"""

ODT_META = """<?xml version="1.0" encoding="UTF-8"?>
<office:document-meta xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" xmlns:meta="urn:oasis:names:tc:opendocument:xmlns:meta:1.0" office:version="1.3"><office:meta><meta:generator>focus-ops</meta:generator><meta:title>Quiz / Exam Log</meta:title></office:meta></office:document-meta>
"""

ODT_MANIFEST = """<?xml version="1.0" encoding="UTF-8"?>
<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" manifest:version="1.3">
 <manifest:file-entry manifest:full-path="/" manifest:version="1.3" manifest:media-type="application/vnd.oasis.opendocument.text"/>
 <manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>
 <manifest:file-entry manifest:full-path="styles.xml" manifest:media-type="text/xml"/>
 <manifest:file-entry manifest:full-path="meta.xml" manifest:media-type="text/xml"/>
</manifest:manifest>
"""


def _minutes(seconds: float) -> str:
    value = float(seconds) / 60.0
    if abs(value - round(value)) < 0.001:
        return str(int(round(value)))
    return f"{value:.2f}".rstrip("0").rstrip(".")


def _notes_xml(notes: str) -> str:
    notes = notes.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not notes:
        return "(add your grade notes here)"
    paragraphs = [escape(part) for part in notes.split("\n")]
    return "</text:p><text:p>".join(paragraphs)


def create_log_document(
    session: dict[str, Any], work_dir: str | os.PathLike[str]
) -> Path:
    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    document = session.get("document", {})
    notes_path = work / "grade_notes.txt"
    if notes_path.exists():
        notes = notes_path.read_text(encoding="utf-8", errors="replace")
    else:
        notes = str(session.get("grade_notes", ""))
    replacements = {
        "__DATE__": escape(time.strftime("%Y-%m-%d %H:%M")),
        "__SOURCE__": escape(str(document.get("source", ""))),
        "__EXAM_MINUTES__": _minutes(session.get("exam_seconds", session.get("duration_seconds", 0))),
        "__GRADE_MINUTES__": _minutes(session.get("grade_seconds", 0)),
        "__SESSION_ID__": escape(str(session.get("id", ""))),
        "__GRADE_NOTES__": _notes_xml(notes),
    }
    template = session.get("settings", {}).get("log_template")
    if template:
        template_path = Path(template).expanduser()
        if template_path.exists() and template_path.suffix.lower() == ".odt":
            with zipfile.ZipFile(template_path) as source:
                entries = [(info, source.read(info.filename)) for info in source.infolist()]
            content = next(
                data for info, data in entries if info.filename == "content.xml"
            ).decode("utf-8")
            for key, value in replacements.items():
                content = content.replace(key, value)
            target = work / "quiz-log.odt"
            with zipfile.ZipFile(target, "w") as archive:
                for info, data in entries:
                    if info.filename == "content.xml":
                        data = content.encode("utf-8")
                    if info.filename == "mimetype":
                        archive.writestr(info, data, compress_type=zipfile.ZIP_STORED)
                    else:
                        archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
            return target
        if template_path.exists() and template_path.suffix.lower() == ".fodt":
            content = template_path.read_text(encoding="utf-8", errors="replace")
            for key, value in replacements.items():
                content = content.replace(key, value)
            target = work / "quiz-log.fodt"
            target.write_text(content, encoding="utf-8")
            return target
    content = ODT_CONTENT
    for key, value in replacements.items():
        content = content.replace(key, value)
    target = work / "quiz-log.odt"
    with zipfile.ZipFile(target, "w") as archive:
        info = zipfile.ZipInfo("mimetype")
        archive.writestr(
            info,
            "application/vnd.oasis.opendocument.text",
            compress_type=zipfile.ZIP_STORED,
        )
        archive.writestr("content.xml", content, compress_type=zipfile.ZIP_DEFLATED)
        archive.writestr("styles.xml", ODT_STYLES, compress_type=zipfile.ZIP_DEFLATED)
        archive.writestr("meta.xml", ODT_META, compress_type=zipfile.ZIP_DEFLATED)
        archive.writestr(
            "META-INF/manifest.xml", ODT_MANIFEST, compress_type=zipfile.ZIP_DEFLATED
        )
    return target


def open_log_document(path: str | os.PathLike[str]) -> str | None:
    target = Path(path)
    if not target.exists():
        return None
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if soffice:
        command = [soffice, "--writer", "--nologo", "--norestore", str(target)]
    else:
        opener = shutil.which("xdg-open")
        if not opener:
            return None
        command = [opener, str(target)]
    try:
        subprocess.Popen(
            command,
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
    except Exception:
        return None
    return command[0]
