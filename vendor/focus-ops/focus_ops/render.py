from __future__ import annotations

import base64
import io
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from .util import cache_dir

try:
    from bs4 import BeautifulSoup, NavigableString, Tag
except Exception:
    BeautifulSoup = None
    NavigableString = None
    Tag = None

try:
    from PIL import Image, ImageOps, ImageTk
except Exception:
    Image = None
    ImageOps = None
    ImageTk = None

MATH_RE = re.compile(
    r"\\\[(.+?)\\\]|\\\((.+?)\\\)|\$\$(.+?)\$\$|(?<![\\$])\$(?!\s)([^$\n]+?)(?<!\s)\$(?!\$)",
    re.S,
)
BLOCK_TAGS = {
    "p",
    "div",
    "section",
    "article",
    "header",
    "footer",
    "main",
    "ul",
    "ol",
    "table",
    "tr",
    "blockquote",
    "figure",
    "figcaption",
    "dl",
    "dt",
    "dd",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
}
SKIP_TAGS = {"script", "style", "head", "title", "meta", "link", "svg", "noscript"}


@dataclass
class Block:
    kind: str
    text: str = ""
    style: frozenset[str] = field(default_factory=frozenset)
    src: str = ""
    latex: str = ""
    display: bool = False


def html_to_blocks(html: str) -> list[Block]:
    if not html:
        return []
    if BeautifulSoup is not None:
        soup = BeautifulSoup(html, "html.parser")
        blocks: list[Block] = []
        for child in soup.children:
            _walk(child, frozenset(), blocks)
        return _tidy(blocks)
    return _tidy(_fallback_blocks(html))


def _walk(node: Any, style: frozenset[str], blocks: list[Block]) -> None:
    if NavigableString is not None and isinstance(node, NavigableString):
        _emit_text(str(node), style, blocks)
        return
    if Tag is None or not isinstance(node, Tag):
        return
    name = (node.name or "").lower()
    if name in SKIP_TAGS:
        return
    if name == "br":
        _emit_newline(blocks)
        return
    if name == "hr":
        blocks.append(Block("hr"))
        return
    if name == "img":
        src = node.get("src") or node.get("data-src") or ""
        if src:
            blocks.append(Block("image", src=src, style=style))
        return
    if name in {"audio", "video"}:
        blocks.append(Block("text", text="[media]", style=style | {"muted"}))
        return

    child_style = style
    if name in {"b", "strong"}:
        child_style = child_style | {"bold"}
    elif name in {"i", "em"}:
        child_style = child_style | {"italic"}
    elif name in {"u", "ins"}:
        child_style = child_style | {"underline"}
    elif name in {"s", "strike", "del"}:
        child_style = child_style | {"strike"}
    elif name == "code":
        child_style = child_style | {"code"}
    elif name == "pre":
        child_style = child_style | {"pre", "code"}
    elif name in {"sub", "sup"}:
        child_style = child_style | {"small"}
    elif name == "small":
        child_style = child_style | {"small"}
    elif name in {"h1", "h2", "h3", "h4", "h5", "h6"}:
        child_style = child_style | {name}

    if name in BLOCK_TAGS:
        _emit_newline(blocks)
    if name == "li":
        _emit_text("\u2022 ", child_style, blocks)
    if name in {"td", "th"}:
        _emit_text(" | ", style, blocks)

    for child in node.children:
        _walk(child, child_style, blocks)

    if name in BLOCK_TAGS:
        _emit_newline(blocks)


def _emit_text(text: str, style: frozenset[str], blocks: list[Block]) -> None:
    if not text:
        return
    if "pre" not in style:
        text = re.sub(r"[ \t\r\n]+", " ", text)
    if not text:
        return
    position = 0
    for match in MATH_RE.finditer(text):
        before = text[position : match.start()]
        if before:
            blocks.append(Block("text", text=before, style=style))
        latex = next(group for group in match.groups() if group is not None)
        display = match.group(1) is not None or match.group(3) is not None
        blocks.append(Block("math", latex=latex.strip(), display=display, style=style))
        position = match.end()
    tail = text[position:]
    if tail:
        blocks.append(Block("text", text=tail, style=style))


def _emit_newline(blocks: list[Block]) -> None:
    if not blocks or blocks[-1].kind == "newline":
        return
    blocks.append(Block("newline"))


def _tidy(blocks: list[Block]) -> list[Block]:
    result: list[Block] = []
    blank = 0
    for block in blocks:
        if block.kind == "text" and not block.text.strip():
            if block.text:
                block = Block("text", text=" ", style=block.style)
        if block.kind == "newline":
            blank += 1
            if blank > 2:
                continue
        else:
            blank = 0
        if block.kind == "text" and result and result[-1].kind == "text":
            if result[-1].style == block.style:
                result[-1] = Block(
                    "text", text=result[-1].text + block.text, style=block.style
                )
                continue
        result.append(block)
    while result and result[-1].kind == "newline":
        result.pop()
    return result


def _fallback_blocks(html: str) -> list[Block]:
    html = re.sub(r"(?is)<(script|style).*?</\1>", "", html)
    html = re.sub(
        r'(?is)<img[^>]+src=["\']([^"\']+)["\'][^>]*>',
        lambda m: f" \x00IMG:{m.group(1)}\x00 ",
        html,
    )
    html = re.sub(r"(?is)<br\s*/?>", "\n", html)
    html = re.sub(r"(?is)</(p|div|li|tr|h[1-6])>", "\n", html)
    text = re.sub(r"(?s)<[^>]+>", "", html)
    import html as html_module

    text = html_module.unescape(text)
    blocks: list[Block] = []
    for piece in re.split(r"(\x00IMG:[^\x00]*\x00|\n)", text):
        if not piece:
            continue
        if piece.startswith("\x00IMG:"):
            blocks.append(Block("image", src=piece[5:-1]))
        elif piece == "\n":
            _emit_newline(blocks)
        else:
            _emit_text(piece, frozenset(), blocks)
    return blocks


def strip_html(html: str) -> str:
    if not html:
        return ""
    if BeautifulSoup is not None:
        return BeautifulSoup(html, "html.parser").get_text(" ", strip=True)
    text = re.sub(r"(?s)<[^>]+>", " ", html)
    import html as html_module

    return re.sub(r"\s+", " ", html_module.unescape(text)).strip()


class Renderer:
    def __init__(self, text_widget: Any, root: Any, ui_config: dict[str, Any]) -> None:
        self.text = text_widget
        self.root = root
        self.config = ui_config
        self.photos: list[Any] = []
        self.photo_cache: dict[str, Any] = {}
        self.math_cache: dict[tuple[str, bool], Any] = {}
        self._tags_ready = False
        self._setup_tags()

    def _font(self, family: str, size: int, weight: str = "normal", slant: str = "roman"):
        import tkinter.font as tkfont

        return tkfont.Font(self.root, family=family, size=size, weight=weight, slant=slant)

    def _setup_tags(self) -> None:
        family = self.config.get("font_family", "DejaVu Sans")
        code_family = self.config.get("code_font", "DejaVu Sans Mono")
        size = int(self.config.get("font_size", 16))
        code_size = int(self.config.get("code_size", 14))
        body = self._font(family, size)
        bold = self._font(family, size, "bold")
        italic = self._font(family, size, slant="italic")
        both = self._font(family, size, "bold", "italic")
        code = self._font(code_family, code_size)
        small = self._font(family, max(9, size - 2))
        tags = {
            "body": {"font": body},
            "bold": {"font": bold},
            "italic": {"font": italic},
            "bolditalic": {"font": both},
            "code": {"font": code, "background": "#1f2430", "foreground": "#c0caf5"},
            "pre": {"font": code, "background": "#1b1f2a", "lmargin1": 24, "lmargin2": 24, "spacing1": 6, "spacing3": 6},
            "h1": {"font": self._font(family, size + 8, "bold"), "spacing1": 10, "spacing3": 4},
            "h2": {"font": self._font(family, size + 5, "bold"), "spacing1": 8, "spacing3": 3},
            "h3": {"font": self._font(family, size + 3, "bold"), "spacing1": 6, "spacing3": 2},
            "h4": {"font": self._font(family, size + 2, "bold")},
            "h5": {"font": bold},
            "h6": {"font": bold},
            "small": {"font": small},
            "muted": {"foreground": "#8b93a7"},
            "link": {"foreground": "#7aa2f7", "underline": 1},
            "underline": {"underline": 1},
            "strike": {"overstrike": 1},
            "center": {"justify": "center"},
            "hr": {"foreground": "#3b4252"},
        }
        for name, options in tags.items():
            self.text.tag_configure(name, **options)
        self._tags_ready = True

    def clear(self) -> None:
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")

    def render(self, html: str, media_dir: Path | None) -> None:
        self.clear()
        blocks = html_to_blocks(html or "")
        newline_count = 0
        for block in blocks:
            if block.kind == "newline":
                if newline_count < 2:
                    self.text.insert("end", "\n")
                newline_count += 1
                continue
            newline_count = 0
            if block.kind == "text":
                self._insert_text(block)
            elif block.kind == "image":
                self._insert_image(block.src, media_dir)
            elif block.kind == "math":
                self._insert_math(block.latex, block.display)
            elif block.kind == "hr":
                self.text.insert("end", "\u2500" * 64 + "\n", ("hr",))
        self.text.configure(state="disabled")

    def _insert_text(self, block: Block) -> None:
        tags: list[str] = []
        style = block.style
        if "bold" in style and "italic" in style:
            tags.append("bolditalic")
        elif "bold" in style:
            tags.append("bold")
        elif "italic" in style:
            tags.append("italic")
        if "pre" in style:
            tags.append("pre")
        elif "code" in style:
            tags.append("code")
        if "underline" in style:
            tags.append("underline")
        if "strike" in style:
            tags.append("strike")
        if "muted" in style:
            tags.append("muted")
        if "small" in style:
            tags.append("small")
        for heading in ("h1", "h2", "h3", "h4", "h5", "h6"):
            if heading in style:
                tags.append(heading)
                break
        if tags:
            self.text.insert("end", block.text, tuple(tags))
        else:
            self.text.insert("end", block.text)

    def _insert_image(self, src: str, media_dir: Path | None) -> None:
        photo = self._load_photo(src, media_dir)
        if photo is not None:
            self.text.insert("end", "\n")
            self.text.image_create("end", image=photo, padx=4, pady=4, align="center")
            self.text.insert("end", "\n")
            return
        name = src.rsplit("/", 1)[-1]
        self.text.insert("end", f"[image: {name}]", ("muted",))

    def _load_photo(self, src: str, media_dir: Path | None) -> Any:
        if not src or src.startswith(("http://", "https://")):
            return None
        key = (
            f"{media_dir}|{src}|{self.config.get('max_image_width')}|"
            f"{self.config.get('max_image_height')}"
        )
        if key in self.photo_cache:
            return self.photo_cache[key]
        max_width = int(self.config.get("max_image_width", 900))
        max_height = int(self.config.get("max_image_height", 620))
        try:
            if src.startswith("data:image/"):
                header, _, payload = src.partition(",")
                if "svg" in header:
                    return None
                raw = base64.b64decode(payload)
                if Image is None or ImageTk is None or len(raw) > 20 * 1024 * 1024:
                    return None
                image = Image.open(io.BytesIO(raw))
            else:
                if media_dir is None:
                    return None
                base = media_dir.resolve()
                path = (base / unquote(src)).resolve()
                if path != base and base not in path.parents:
                    return None
                if not path.exists():
                    return None
                if Image is None or ImageTk is None:
                    import tkinter as tk

                    photo = tk.PhotoImage(file=str(path))
                    self.photo_cache[key] = photo
                    self.photos.append(photo)
                    return photo
                image = Image.open(path)
            if ImageOps is not None:
                image = ImageOps.exif_transpose(image)
            image.thumbnail((max_width, max_height), Image.LANCZOS)
            if image.mode not in ("RGB", "RGBA"):
                image = image.convert("RGBA")
            photo = ImageTk.PhotoImage(image)
            self.photo_cache[key] = photo
            self.photos.append(photo)
            return photo
        except Exception:
            return None

    def _insert_math(self, latex: str, display: bool) -> None:
        photo = self._math_photo(latex, display)
        if photo is None:
            self.text.insert("end", f"$ {latex} $", ("code",))
            return
        if display:
            self.text.insert("end", "\n")
        self.text.image_create("end", image=photo, padx=2, align="center")
        if display:
            self.text.insert("end", "\n")

    def _math_photo(self, latex: str, display: bool) -> Any:
        key = (latex, display)
        if key in self.math_cache:
            return self.math_cache[key]
        try:
            import matplotlib

            matplotlib.use("Agg")
            from matplotlib import mathtext

            fd, name = tempfile.mkstemp(suffix=".png", dir=str(cache_dir()))
            import os

            os.close(fd)
            expression = f"${latex}$"
            try:
                mathtext.math_to_image(
                    expression, name, dpi=200, format="png", color="#e6e6e6"
                )
            except TypeError:
                mathtext.math_to_image(expression, name, dpi=200, format="png")
            import tkinter as tk

            photo = tk.PhotoImage(file=name)
            os.unlink(name)
            self.math_cache[key] = photo
            self.photos.append(photo)
            return photo
        except Exception:
            return None
