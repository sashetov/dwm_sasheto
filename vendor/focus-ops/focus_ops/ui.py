from __future__ import annotations

import html
import os
import signal
import time
import tkinter as tk
import tkinter.font as tkfont
import traceback
from pathlib import Path
from typing import Any, Callable

from . import x11
from .render import Renderer
from .session import (
    finish_session,
    record_result,
    save_session,
    save_solution,
    score,
    summary_text,
    write_artifacts,
)
from .util import fmt_duration, log, tail

BG = "#0d1117"
PANEL = "#161b22"
BORDER = "#30363d"
FG = "#e6edf3"
MUTED = "#8b949e"
ACCENT = "#7aa2f7"
SUCCESS = "#9ece6a"
WARN = "#e0af68"
DANGER = "#f7768e"
CODE_BG = "#0b0f14"
CODE_FG = "#d6deeb"


class FocusUI:
    def __init__(
        self,
        root: tk.Tk,
        session: dict[str, Any],
        config: dict[str, Any],
        *,
        grab: bool = True,
        auto_close_ms: int | None = None,
    ) -> None:
        self.root = root
        self.session = session
        self.config = config
        self.ui_config = config.get("ui", {})
        self.lock_config = config.get("lock", {})
        self.items: list[dict[str, Any]] = session.get("items", [])
        self.media_dir = (
            Path(session["media_dir"]) if session.get("media_dir") else None
        )
        self.mode = session.get("mode", "flash")
        self.document = session.get("document") or {}
        self.doc_pages = [Path(page) for page in self.document.get("pages", [])]
        self.doc_index = 0
        self.doc_fit = "width"
        self.doc_zoom = 1.0
        self.doc_photo: Any = None
        self.doc_render_job: str | None = None
        self.notes_frame: tk.Frame | None = None
        self.grade_notes: tk.Text | None = None
        self.last_notes_save = 0.0
        if self.mode == "document":
            self.phase = (
                "exam"
                if time.time() < float(session.get("exam_end", 0))
                else "docgrade"
            )
            self.phase_end = (
                float(session.get("exam_end", 0))
                if self.phase == "exam"
                else float(session.get("end", 0))
            )
        else:
            self.phase = ""
            self.phase_end = 0.0
        self.grab_enabled = grab
        self.auto_close_ms = auto_close_ms
        self.index = self._next_index()
        self.item: dict[str, Any] | None = None
        self.stage = "prompt"
        self.item_start = time.time()
        self.emergency_start: float | None = None
        self.emergency_job: str | None = None
        self.time_up_done = False
        self.grade_deadline: float | None = None
        self.auto_finish_at: float | None = None
        self.done = False
        self._photos: list[Any] = []
        self._closing = False

        if not self.session.get("started"):
            started = time.time()
            self.session["started"] = started
            if self.mode == "document":
                exam_seconds = float(self.session.get("exam_seconds", 0))
                grade_seconds = float(self.session.get("grade_seconds", 0))
                self.session["exam_end"] = started + exam_seconds
                self.session["end"] = started + exam_seconds + grade_seconds
            if self.mode == "document":
                self.phase = (
                    "exam"
                    if time.time() < float(self.session.get("exam_end", 0))
                    else "docgrade"
                )
                self.phase_end = (
                    float(self.session.get("exam_end", 0))
                    if self.phase == "exam"
                    else float(self.session.get("end", 0))
                )
        save_session(self.session)

        self.font = self._font(self.ui_config.get("font_family", "DejaVu Sans"), int(self.ui_config.get("font_size", 16)))
        self.big_font = self._font(self.ui_config.get("font_family", "DejaVu Sans"), int(self.ui_config.get("font_size", 16)) + 5, "bold")
        self.mono_font = self._font(self.ui_config.get("code_font", "DejaVu Sans Mono"), int(self.ui_config.get("code_size", 14)))
        self.timer_font = self._font(self.ui_config.get("code_font", "DejaVu Sans Mono"), int(self.ui_config.get("font_size", 16)) + 6, "bold")

        self._setup_window()
        self._build()
        self._bind_keys()
        if self.mode == "document":
            self._start_document()
        else:
            self._start_item()
        self._schedule()

        if self.grab_enabled:
            self.root.after(50, self._ensure_grab)
        if self.auto_close_ms:
            self.root.after(auto_close_ms, self._auto_close)

    def _dbg(self, message: str) -> None:
        if os.environ.get("FOCUS_OPS_DEBUG"):
            log(f"focus-ops ui: {message}")

    def _font(self, family: str, size: int, weight: str = "normal") -> tkfont.Font:
        return tkfont.Font(self.root, family=family, size=size, weight=weight)

    def _setup_window(self) -> None:
        self.root.title("focus-ops")
        self.root.configure(bg="#000000")
        self.root.overrideredirect(True)
        self.root.protocol("WM_DELETE_WINDOW", lambda: None)
        screens = x11.monitors()
        if screens:
            left, top, width, height = x11.bounding_box(screens)
            primary = next((s for s in screens if s["primary"]), screens[0])
        else:
            left, top = 0, 0
            width, height = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            primary = {"x": 0, "y": 0, "width": width, "height": height}
        self.root.geometry(f"{width}x{height}+{max(0, left)}+{max(0, top)}")
        self.container = tk.Frame(self.root, bg=BG)
        self.container.place(
            x=primary["x"] - left,
            y=primary["y"] - top,
            width=primary["width"],
            height=primary["height"],
        )
        self.root.update_idletasks()
        self.root.deiconify()
        self.root.lift()
        try:
            self.root.attributes("-topmost", True)
        except tk.TclError:
            pass
        self.root.update()
        self.root.focus_force()

    def _ensure_grab(self) -> None:
        if not self.grab_enabled or self.done:
            return
        for _ in range(20):
            try:
                self.root.grab_set_global()
                self.root.focus_force()
                if self.root.grab_current() == self.root:
                    return
            except tk.TclError:
                pass
            self.root.after(100)
            self.root.update()
        log("focus-ops: could not acquire global input grab")
        self._abort("grab_failed")

    def _build(self) -> None:
        header = tk.Frame(self.container, bg=PANEL, height=58)
        header.pack(side="top", fill="x")
        header.pack_propagate(False)
        self.title_label = tk.Label(
            header, text="focus-ops", bg=PANEL, fg=FG, font=self.big_font, anchor="w"
        )
        self.title_label.pack(side="left", padx=(24, 12))
        self.progress_label = tk.Label(
            header, text="", bg=PANEL, fg=MUTED, font=self.font, anchor="w"
        )
        self.progress_label.pack(side="left", padx=12)
        self.timer_label = tk.Label(
            header, text="--:--", bg=PANEL, fg=ACCENT, font=self.timer_font, anchor="e"
        )
        self.timer_label.pack(side="right", padx=(12, 24))

        self.footer = tk.Frame(self.container, bg=PANEL, height=76)
        self.footer.pack(side="bottom", fill="x")
        self.footer.pack_propagate(False)
        self.hint_label = tk.Label(
            self.footer, text="", bg=PANEL, fg=MUTED, font=self.font, anchor="w"
        )
        self.hint_label.pack(side="left", padx=24)
        self.button_frame = tk.Frame(self.footer, bg=PANEL)
        self.button_frame.pack(side="right", padx=18, pady=12)

        self.body = tk.Frame(self.container, bg=BG)
        self.body.pack(side="top", fill="both", expand=True)

        if self.mode == "document":
            self._build_document_body()
        elif self.mode == "problem":
            self._build_problem_body()
        else:
            self._build_flash_body()

    def _text_widget(self, parent: tk.Widget, font: tkfont.Font, wrap: str = "word") -> tk.Text:
        frame = tk.Frame(parent, bg=BG)
        text = tk.Text(
            frame,
            wrap=wrap,
            bg=BG,
            fg=FG,
            insertbackground=FG,
            selectbackground="#264f78",
            font=font,
            padx=34,
            pady=22,
            spacing1=2,
            spacing3=4,
            relief="flat",
            highlightthickness=0,
            state="disabled",
        )
        scroll = tk.Scrollbar(
            frame,
            orient="vertical",
            command=text.yview,
            bg=PANEL,
            troughcolor=BG,
            activebackground=BORDER,
            relief="flat",
        )
        text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        text.pack(side="left", fill="both", expand=True)
        frame.pack(fill="both", expand=True)
        text.bind("<Button-4>", lambda _e: text.yview_scroll(-3, "units"))
        text.bind("<Button-5>", lambda _e: text.yview_scroll(3, "units"))
        return text

    def _build_flash_body(self) -> None:
        self.text = self._text_widget(self.body, self.font)
        self.renderer = Renderer(self.text, self.root, self.ui_config)

    def _build_problem_body(self) -> None:
        paned = tk.PanedWindow(
            self.body,
            orient="horizontal",
            bg=BORDER,
            sashwidth=6,
            sashrelief="flat",
            borderwidth=0,
        )
        paned.pack(fill="both", expand=True)
        left = tk.Frame(paned, bg=BG)
        right = tk.Frame(paned, bg=CODE_BG)
        paned.add(left, minsize=360, stretch="always")
        paned.add(right, minsize=360, stretch="always")
        self.problem_text = self._text_widget(left, self.font)
        self.problem_renderer = Renderer(self.problem_text, self.root, self.ui_config)

        label = tk.Label(
            right,
            text="scratch  ·  Ctrl+Enter reveal  ·  Ctrl+S save",
            bg=CODE_BG,
            fg=MUTED,
            font=self.font,
            anchor="w",
            padx=14,
            pady=8,
        )
        label.pack(side="top", fill="x")
        code_frame = tk.Frame(right, bg=CODE_BG)
        code_frame.pack(fill="both", expand=True)
        self.code_text = tk.Text(
            code_frame,
            wrap="none",
            undo=True,
            bg=CODE_BG,
            fg=CODE_FG,
            insertbackground=CODE_FG,
            selectbackground="#264f78",
            font=self.mono_font,
            padx=16,
            pady=14,
            relief="flat",
            highlightthickness=0,
            tabs=("1c",),
        )
        yscroll = tk.Scrollbar(
            code_frame,
            orient="vertical",
            command=self.code_text.yview,
            bg=PANEL,
            troughcolor=CODE_BG,
            activebackground=BORDER,
            relief="flat",
        )
        xscroll = tk.Scrollbar(
            code_frame,
            orient="horizontal",
            command=self.code_text.xview,
            bg=PANEL,
            troughcolor=CODE_BG,
            activebackground=BORDER,
            relief="flat",
        )
        self.code_text.configure(
            yscrollcommand=yscroll.set, xscrollcommand=xscroll.set
        )
        yscroll.pack(side="right", fill="y")
        xscroll.pack(side="bottom", fill="x")
        self.code_text.pack(side="left", fill="both", expand=True)
        self.code_text.bind("<Tab>", self._insert_tab)
        self.code_text.bind("<Control-Return>", lambda _e: self._reveal_problem())
        self.code_text.bind("<Control-s>", lambda _e: self._save_code())
        self.code_text.bind("<Control-S>", lambda _e: self._save_code())

    def _build_document_body(self) -> None:
        self.doc_paned = tk.PanedWindow(
            self.body,
            orient="horizontal",
            bg=BORDER,
            sashwidth=6,
            sashrelief="flat",
            borderwidth=0,
        )
        self.doc_paned.pack(fill="both", expand=True)
        viewer = tk.Frame(self.doc_paned, bg="#111111")
        self.doc_paned.add(viewer, minsize=400, stretch="always")
        self.doc_canvas = tk.Canvas(
            viewer, bg="#111111", highlightthickness=0, xscrollincrement=20, yscrollincrement=20
        )
        vscroll = tk.Scrollbar(
            viewer,
            orient="vertical",
            command=self.doc_canvas.yview,
            bg=PANEL,
            troughcolor=BG,
            activebackground=BORDER,
            relief="flat",
        )
        hscroll = tk.Scrollbar(
            viewer,
            orient="horizontal",
            command=self.doc_canvas.xview,
            bg=PANEL,
            troughcolor=BG,
            activebackground=BORDER,
            relief="flat",
        )
        self.doc_canvas.configure(
            yscrollcommand=vscroll.set, xscrollcommand=hscroll.set
        )
        vscroll.pack(side="right", fill="y")
        hscroll.pack(side="bottom", fill="x")
        self.doc_canvas.pack(side="left", fill="both", expand=True)
        self.doc_canvas.bind("<Configure>", self._doc_on_resize)
        self.doc_canvas.bind("<Button-4>", lambda _e: self.doc_canvas.yview_scroll(-3, "units"))
        self.doc_canvas.bind("<Button-5>", lambda _e: self.doc_canvas.yview_scroll(3, "units"))
        self.doc_canvas.bind("<Button-1>", lambda _e: self.doc_canvas.focus_set())

    def _doc_on_resize(self, _event: Any) -> None:
        if self.doc_render_job:
            try:
                self.root.after_cancel(self.doc_render_job)
            except Exception:
                pass
        self.doc_render_job = self.root.after(150, self._render_doc_page)

    def _render_doc_page(self) -> None:
        self.doc_render_job = None
        if not self.doc_pages:
            self.doc_canvas.delete("all")
            self.doc_canvas.create_text(
                30, 30, anchor="nw", fill=DANGER, font=self.font, text="No document pages"
            )
            return
        width = self.doc_canvas.winfo_width()
        height = self.doc_canvas.winfo_height()
        if width < 80 or height < 80:
            self.root.after(120, self._render_doc_page)
            return
        page = self.doc_pages[self.doc_index]
        try:
            from PIL import Image, ImageTk

            image = Image.open(page)
            if image.mode in ("RGBA", "LA", "P"):
                rgba = image.convert("RGBA")
                background = Image.new("RGB", rgba.size, "white")
                background.paste(rgba, mask=rgba.split()[-1])
                image = background
            else:
                image = image.convert("RGB")
            image_width, image_height = image.size
            if self.doc_fit == "page":
                scale = min((width - 40) / image_width, (height - 40) / image_height)
            else:
                scale = (width - 40) / image_width
            scale *= self.doc_zoom
            scale = max(0.05, min(scale, 4.0))
            new_width = max(1, int(image_width * scale))
            new_height = max(1, int(image_height * scale))
            resampling = getattr(Image, "Resampling", Image).LANCZOS
            image = image.resize((new_width, new_height), resampling)
            photo = ImageTk.PhotoImage(image)
            self.doc_photo = photo
            x = max(0, (width - new_width) // 2)
            self.doc_canvas.delete("all")
            self.doc_canvas.create_image(x, 10, anchor="nw", image=photo)
            self.doc_canvas.configure(
                scrollregion=(0, 0, max(new_width, width), new_height + 20)
            )
        except Exception:
            try:
                photo = tk.PhotoImage(file=str(page))
                self.doc_photo = photo
                self.doc_canvas.delete("all")
                self.doc_canvas.create_image(0, 0, anchor="nw", image=photo)
                self.doc_canvas.configure(
                    scrollregion=(0, 0, photo.width(), photo.height())
                )
            except Exception as exc:
                self.doc_canvas.delete("all")
                self.doc_canvas.create_text(
                    30,
                    30,
                    anchor="nw",
                    fill=DANGER,
                    font=self.font,
                    text=f"Cannot render {page.name}: {exc}",
                )
        self._update_doc_header()

    def _show_doc_page(self, index: int) -> None:
        if not self.doc_pages:
            return
        self.doc_index = max(0, min(index, len(self.doc_pages) - 1))
        self.doc_canvas.yview_moveto(0.0)
        self.doc_canvas.xview_moveto(0.0)
        self._render_doc_page()

    def _doc_nav(self, delta: int) -> str | None:
        if self.mode != "document" or self._is_typing():
            return None
        self._show_doc_page(self.doc_index + delta)
        return "break"

    def _doc_first(self, _event: Any = None) -> str | None:
        if self.mode != "document" or self._is_typing():
            return None
        self._show_doc_page(0)
        return "break"

    def _doc_last(self, _event: Any = None) -> str | None:
        if self.mode != "document" or self._is_typing():
            return None
        self._show_doc_page(len(self.doc_pages) - 1)
        return "break"

    def _doc_zoom(self, factor: float) -> str | None:
        if self.mode != "document" or self._is_typing():
            return None
        self.doc_zoom = max(0.4, min(3.0, self.doc_zoom * factor))
        self._render_doc_page()
        return "break"

    def _doc_fit_toggle(self, _event: Any = None) -> str | None:
        if self.mode != "document" or self._is_typing():
            return None
        self.doc_fit = "page" if self.doc_fit == "width" else "width"
        self.doc_zoom = 1.0
        self._render_doc_page()
        return "break"

    def _update_doc_header(self) -> None:
        if self.mode != "document":
            return
        title = str(self.document.get("title") or "Document")
        phase = "Exam" if self.stage == "exam" else "Grading"
        self.title_label.configure(text=f"{phase}: {title}")
        total = len(self.doc_pages)
        self.progress_label.configure(
            text=f"Page {self.doc_index + 1} / {total}" if total else "No pages"
        )

    def _set_doc_footer(self) -> None:
        self._clear_buttons()
        self._button("Prev  (\u2190)", lambda: self._doc_nav(-1))
        self._button("Next  (\u2192)", lambda: self._doc_nav(1))
        self._button("Fit  (F)", self._doc_fit_toggle)
        self._button("\u2212", lambda: self._doc_zoom(0.85))
        self._button("+", lambda: self._doc_zoom(1.15))
        self._set_hint(
            "\u2190/\u2192 pages   +/- zoom   F fit   Ctrl+S save notes   Esc (hold) abort"
        )

    def _start_document(self) -> None:
        self._dbg(f"start_document now={time.time():.3f} exam_end={self.session.get('exam_end')} end={self.session.get('end')}")
        if not self.doc_pages:
            self.stage = "exam"
            self._update_doc_header()
            self._set_doc_footer()
            return
        now = time.time()
        if now >= float(self.session.get("end", 0)):
            self._document_finish()
            return
        if now >= float(self.session.get("exam_end", 0)):
            self._start_doc_grade()
            return
        self.stage = "exam"
        self.phase = "exam"
        self.phase_end = float(self.session.get("exam_end", 0))
        self.doc_index = 0
        self._render_doc_page()
        self._update_doc_header()
        self._set_doc_footer()
        self.root.focus_force()

    def _start_doc_grade(self) -> None:
        self._dbg(f"start_doc_grade now={time.time():.3f} end={self.session.get('end')}")
        if self.mode != "document":
            return
        self.stage = "docgrade"
        self.phase = "docgrade"
        self.phase_end = float(self.session.get("end", 0))
        self._build_notes_pane()
        self._update_doc_header()
        self._set_doc_footer()
        self._render_doc_page()
        self._set_hint(
            "You are grading now \u2014 notes on paper   \u2190/\u2192 pages   "
            "unlocks automatically at the timer   Esc (hold) abort"
        )

    def _notes_path(self) -> Path:
        from .session import session_work_dir

        return session_work_dir(self.session["id"]) / "grade_notes.txt"

    def _build_notes_pane(self) -> None:
        if self.notes_frame is not None:
            return
        self.notes_frame = tk.Frame(self.doc_paned, bg=PANEL)
        self.doc_paned.add(self.notes_frame, minsize=280, stretch="never")
        heading = tk.Label(
            self.notes_frame,
            text="You are grading now",
            bg=PANEL,
            fg=ACCENT,
            font=self.font,
            anchor="w",
            padx=16,
            pady=16,
        )
        heading.pack(side="top", fill="x")
        body = tk.Label(
            self.notes_frame,
            text=(
                "Take notes on paper. This phase is locked and cannot be skipped early.\n\n"
                "When the timer ends, the quiz log opens in LibreOffice: type your grade "
                "notes into the Error log / Success log sections there."
            ),
            bg=PANEL,
            fg=MUTED,
            font=self.font,
            anchor="nw",
            justify="left",
            wraplength=360,
            padx=16,
            pady=8,
        )
        body.pack(side="top", fill="both", expand=True)
        self.grade_notes = None
        self.root.update_idletasks()
        total = self.doc_paned.winfo_width()
        if total > 700:
            self.doc_paned.sash_place(0, int(total * 0.70), 0)

    def _save_grade_notes(self) -> str | None:
        if self.grade_notes is None:
            return None
        text = self.grade_notes.get("1.0", "end-1c")
        self.session["grade_notes"] = text
        try:
            from .util import atomic_write_text

            atomic_write_text(self._notes_path(), text)
        except Exception:
            pass
        self.last_notes_save = time.time()
        return text

    def _document_finish(self) -> None:
        self._dbg(f"document_finish now={time.time():.3f} stage={self.stage} end={self.session.get('end')}")
        self._save_grade_notes()
        self._finish()

    def _tick_document(self) -> None:
        now = time.time()
        remaining = 0.0
        if self.stage == "exam":
            remaining = float(self.session.get("exam_end", 0)) - now
            if remaining <= 0:
                self._start_doc_grade()
                remaining = float(self.session.get("end", 0)) - now
                self._dbg(f"after start grade remaining={remaining:.3f}")
        elif self.stage == "docgrade":
            remaining = float(self.session.get("end", 0)) - now
            self._dbg(f"tick docgrade remaining={remaining:.3f}")
            if remaining <= 0:
                self._document_finish()
                return
            if now - self.last_notes_save > 10:
                self._save_grade_notes()
        color = WARN if remaining < 300 else ACCENT
        self.timer_label.configure(text=fmt_duration(max(0.0, remaining)), fg=color)

    def _insert_tab(self, _event: Any) -> str:
        self.code_text.insert("insert", "    ")
        return "break"

    def _bind_keys(self) -> None:
        self.root.bind_all("<space>", self._on_space)
        for number in range(1, 5):
            self.root.bind_all(f"<Key-{number}>", self._on_number)
        self.root.bind_all("<KeyPress-Escape>", self._on_escape_press)
        self.root.bind_all("<KeyRelease-Escape>", self._on_escape_release)
        self.root.bind_all("<Key-s>", self._on_skip_key)
        self.root.bind_all("<Key-S>", self._on_skip_key)
        self.root.bind_all("<Control-q>", lambda _e: "break")
        self.root.bind_all("<Alt-F4>", lambda _e: "break")
        self.root.bind_all("<F4>", lambda _e: "break")
        self.root.bind_all("<Left>", lambda _e: self._doc_nav(-1))
        self.root.bind_all("<Right>", lambda _e: self._doc_nav(1))
        self.root.bind_all("<Prior>", lambda _e: self._doc_nav(-1))
        self.root.bind_all("<Next>", lambda _e: self._doc_nav(1))
        self.root.bind_all("<Home>", self._doc_first)
        self.root.bind_all("<End>", self._doc_last)
        self.root.bind_all("<plus>", lambda _e: self._doc_zoom(1.15))
        self.root.bind_all("<equal>", lambda _e: self._doc_zoom(1.15))
        self.root.bind_all("<minus>", lambda _e: self._doc_zoom(0.85))
        self.root.bind_all("<Key-f>", self._doc_fit_toggle)
        self.root.bind_all("<Key-F>", self._doc_fit_toggle)

    def _is_typing(self) -> bool:
        focus = self.root.focus_get()
        if self.mode == "problem":
            return focus is getattr(self, "code_text", None)
        if self.mode == "document":
            return self.grade_notes is not None and focus is self.grade_notes
        return False

    def _on_space(self, _event: Any) -> str | None:
        if self._is_typing():
            return None
        if self.mode == "flash" and self.stage == "prompt":
            self._reveal_flash()
            return "break"
        if self.stage == "summary":
            self._finish()
            return "break"
        return None

    def _on_skip_key(self, _event: Any) -> str | None:
        if self._is_typing():
            return None
        if self.mode == "flash" and self.stage == "prompt":
            self._skip()
            return "break"
        return None

    def _on_number(self, event: Any) -> str | None:
        if self._is_typing():
            return None
        if self.stage not in {"answer", "grade"}:
            return None
        try:
            number = int(event.keysym)
        except (TypeError, ValueError):
            return None
        if self.mode == "flash" and 1 <= number <= 4:
            self._grade(number)
            return "break"
        if self.mode == "problem" and 1 <= number <= 3:
            self._grade_problem(number)
            return "break"
        return None

    def _on_escape_press(self, _event: Any) -> str | None:
        if self.stage == "summary":
            return None
        if self.emergency_start is not None:
            return "break"
        self.emergency_start = time.time()
        self._tick_emergency()
        return "break"

    def _on_escape_release(self, _event: Any) -> str | None:
        if self.stage == "summary":
            return None
        self.emergency_start = None
        if self.emergency_job:
            try:
                self.root.after_cancel(self.emergency_job)
            except Exception:
                pass
            self.emergency_job = None
        self._set_hint(self._default_hint())
        return "break"

    def _tick_emergency(self) -> None:
        if self.emergency_start is None:
            return
        hold = float(self.lock_config.get("emergency_hold_seconds", 5))
        elapsed = time.time() - self.emergency_start
        remaining = max(0.0, hold - elapsed)
        if remaining <= 0:
            self._abort("emergency")
            return
        self._set_hint(f"Hold Esc to abort: {remaining:0.1f}s")
        self.emergency_job = self.root.after(100, self._tick_emergency)

    def _default_hint(self) -> str:
        if self.stage == "summary":
            return "Enter to unlock"
        if self.mode == "flash":
            if self.stage == "prompt":
                return "Space: reveal   S: skip   Esc (hold): abort"
            return "1 Again   2 Hard   3 Good   4 Easy"
        if self.stage == "work":
            return "Ctrl+Enter: reveal reference   Esc (hold): abort"
        if self.stage == "grade":
            return "1 Failed   2 Partial   3 Solved"
        return ""

    def _set_hint(self, text: str) -> None:
        self.hint_label.configure(text=text)

    def _clear_buttons(self) -> None:
        for child in self.button_frame.winfo_children():
            child.destroy()

    def _button(self, label: str, command: Callable[[], None], color: str = ACCENT) -> tk.Button:
        button = tk.Button(
            self.button_frame,
            text=label,
            command=command,
            bg=PANEL,
            fg=color,
            activebackground=BORDER,
            activeforeground=FG,
            font=self.font,
            relief="flat",
            highlightthickness=0,
            padx=18,
            pady=8,
            cursor="hand2",
        )
        button.pack(side="left", padx=6)
        return button

    def _next_index(self) -> int:
        answered = {result.get("id") for result in self.session.get("results", [])}
        for index, item in enumerate(self.items):
            if item.get("id") not in answered:
                return index
        return len(self.items)

    def _start_item(self) -> None:
        if self.index >= len(self.items):
            self._summary()
            return
        self.item = self.items[self.index]
        self.item_start = time.time()
        if self.mode == "problem":
            self._show_problem()
        else:
            self._show_flash_prompt()

    def _header_common(self, title: str) -> None:
        self.title_label.configure(text=title)
        total = len(self.items)
        current = min(self.index + 1, total) if total else 0
        self.progress_label.configure(text=f"{current} / {total}")

    def _show_flash_prompt(self) -> None:
        assert self.item is not None
        self.stage = "prompt"
        self._header_common(str(self.item.get("deck", "Anki")))
        self.renderer.render(str(self.item.get("prompt", "")), self.media_dir)
        self._clear_buttons()
        self._button("Show answer  (Space)", self._reveal_flash)
        self._button("Skip  (S)", self._skip, MUTED)
        self._set_hint(self._default_hint())
        self.root.focus_force()

    def _reveal_flash(self) -> None:
        assert self.item is not None
        if self.stage != "prompt":
            return
        self.stage = "answer"
        combined = (
            str(self.item.get("prompt", ""))
            + "<hr>"
            + str(self.item.get("answer", ""))
        )
        self.renderer.render(combined, self.media_dir)
        self._clear_buttons()
        self._button("1  Again", lambda: self._grade(1), DANGER)
        self._button("2  Hard", lambda: self._grade(2), WARN)
        self._button("3  Good", lambda: self._grade(3), SUCCESS)
        self._button("4  Easy", lambda: self._grade(4), ACCENT)
        self._set_hint(self._default_hint())
        self.root.focus_force()

    def _grade(self, grade: int) -> None:
        if self.item is None or self.stage != "answer":
            return
        record_result(
            self.session,
            self.item,
            grade,
            time.time() - self.item_start,
            revealed=True,
        )
        save_session(self.session)
        self.grade_deadline = None
        self.index += 1
        if self.index >= len(self.items):
            self._summary()
            return
        self._start_item()

    def _skip(self) -> None:
        self.index += 1
        if self.index >= len(self.items):
            self._summary()
            return
        self._start_item()

    def _show_problem(self) -> None:
        assert self.item is not None
        self.stage = "work"
        meta = self.item.get("meta", {})
        title = str(meta.get("problem") or self.item.get("deck") or "Problem")
        self._header_common(title)
        self.problem_renderer.render(str(self.item.get("prompt", "")), self.media_dir)
        starter = str(meta.get("starter") or "")
        self.code_text.delete("1.0", "end")
        if starter:
            self.code_text.insert("1.0", starter)
        self.code_text.edit_reset()
        self._clear_buttons()
        self._button("Reveal reference  (Ctrl+Enter)", self._reveal_problem)
        self._button("Finish early", self._finish_problem_early, MUTED)
        self._set_hint(self._default_hint())
        self.code_text.focus_set()

    def _save_code(self) -> None:
        if self.item is None or not hasattr(self, "code_text"):
            return
        path = save_solution(self.session, self.item, self.code_text.get("1.0", "end"))
        if path:
            self._set_hint(f"scratch saved: {path}")

    def _problem_combined(self) -> str:
        assert self.item is not None
        return (
            str(self.item.get("prompt", ""))
            + "<hr>"
            + str(self.item.get("answer", ""))
        )

    def _reveal_problem(self) -> None:
        if self.stage != "work":
            return
        self.stage = "grade"
        self._save_code()
        self.problem_renderer.render(self._problem_combined(), self.media_dir)
        self._clear_buttons()
        self._button("1  Failed", lambda: self._grade_problem(1), DANGER)
        self._button("2  Partial", lambda: self._grade_problem(2), WARN)
        self._button("3  Solved", lambda: self._grade_problem(3), SUCCESS)
        self._set_hint(self._default_hint())
        self.root.focus_force()

    def _grade_problem(self, grade: int) -> None:
        if self.item is None or self.stage != "grade":
            return
        self._save_code()
        record_result(
            self.session,
            self.item,
            grade,
            time.time() - self.item_start,
            revealed=True,
        )
        save_session(self.session)
        self.grade_deadline = None
        self.index += 1
        if self.index >= len(self.items):
            self._summary()
        else:
            self._start_item()

    def _finish_problem_early(self) -> None:
        if self.stage == "work":
            self._reveal_problem()

    def _summary(self, reason: str | None = None) -> None:
        self._dbg(f"summary reason={reason}")
        self.stage = "summary"
        self.grade_deadline = None
        if self.session.get("status") == "running":
            finish_session(self.session, "finished", reason)
        save_session(self.session)
        work = write_artifacts(self.session)
        text = summary_text(self.session)
        if hasattr(self, "problem_text"):
            widget = self.problem_text
            renderer = self.problem_renderer
        else:
            widget = self.text
            renderer = self.renderer
        renderer.render(f"<h1>Session complete</h1><pre>{html.escape(text)}</pre>", None)
        self._header_common("Session complete")
        self.progress_label.configure(text=f"log: {work}")
        self._clear_buttons()
        self._button("Finish & unlock  (Enter)", self._finish, SUCCESS)
        grace = float(self.lock_config.get("post_time_grace_seconds", 60))
        self.auto_finish_at = time.time() + grace
        self._dbg(f"auto_finish_at set grace={grace}")
        self._set_hint(f"Enter to unlock (auto in {fmt_duration(grace)})")
        self.timer_label.configure(text=fmt_duration(0), fg=SUCCESS)
        self.root.focus_force()
        self.root.bind_all("<Return>", lambda _e: self._finish())

    def _tick(self) -> None:
        if self.done:
            return
        if self.mode == "document":
            self._tick_document()
            if not self.done:
                self.root.after(250, self._tick)
            return
        if self.stage in {"summary", "grade"}:
            self._dbg(
                f"tick stage={self.stage} auto={self.auto_finish_at} "
                f"deadline={self.grade_deadline}"
            )
        remaining = float(self.session.get("end", time.time())) - time.time()
        if remaining <= 0:
            self.timer_label.configure(text="00:00", fg=DANGER)
        else:
            color = WARN if remaining < 300 else ACCENT
            self.timer_label.configure(text=fmt_duration(remaining), fg=color)
        if remaining <= 0 and not self.time_up_done:
            self._time_up()
        if self.stage == "summary" and self.auto_finish_at is not None:
            left = self.auto_finish_at - time.time()
            if left <= 0:
                self._dbg("auto finish")
                self._finish()
                return
            self._set_hint(f"Enter to unlock (auto in {fmt_duration(left)})")
        if (
            self.stage == "grade"
            and self.grade_deadline is not None
            and time.time() >= self.grade_deadline
        ):
            self._summary("time_elapsed")
        self._dbg("tick scheduled")
        self.root.after(250, self._tick)

    def _time_up(self) -> None:
        if self.done or self.time_up_done or self.stage == "summary":
            return
        self._dbg(f"time up stage={self.stage}")
        self.time_up_done = True
        grace = float(self.lock_config.get("post_time_grace_seconds", 60))
        if self.mode == "flash":
            self._summary("time_elapsed")
            return
        if self.stage == "work":
            self._reveal_problem()
        self.grade_deadline = time.time() + grace
        self._dbg(f"grade_deadline set grace={grace}")
        self._set_hint(
            f"Time is up. Grade yourself: 1 Failed   2 Partial   3 Solved "
            f"(auto-unlock in {fmt_duration(grace)})"
        )

    def _resetsaver(self) -> None:
        if self.done:
            return
        x11.reset_screensaver()
        self.root.after(20000, self._resetsaver)

    def _regrab(self) -> None:
        if self.done:
            return
        if self.grab_enabled:
            try:
                if self.root.grab_current() != self.root:
                    self.root.grab_set_global()
                self.root.focus_force()
                self.root.lift()
            except tk.TclError:
                pass
        self.root.after(int(float(self.lock_config.get("regrab_seconds", 1)) * 1000), self._regrab)

    def _schedule(self) -> None:
        self.root.after(250, self._tick)
        self.root.after(20000, self._resetsaver)
        self.root.after(1000, self._regrab)

    def _finish(self) -> None:
        self._dbg("finish")
        if self.done:
            return
        self.done = True
        self._closing = True
        if self.session.get("status") == "running":
            finish_session(self.session, "finished")
        write_artifacts(self.session)
        save_session(self.session)
        try:
            self.root.grab_release()
        except tk.TclError:
            pass
        self.root.destroy()

    def _abort(self, reason: str) -> None:
        if self.done:
            return
        self.done = True
        self._closing = True
        finish_session(self.session, "aborted", reason)
        save_session(self.session)
        write_artifacts(self.session)
        try:
            self.root.grab_release()
        except tk.TclError:
            pass
        self.root.destroy()

    def _auto_close(self) -> None:
        self.done = True
        try:
            self.root.grab_release()
        except tk.TclError:
            pass
        self.root.destroy()


def run_ui(
    session: dict[str, Any],
    config: dict[str, Any],
    *,
    grab: bool = True,
    auto_close_ms: int | None = None,
) -> int:
    root = tk.Tk()
    app = FocusUI(
        root, session, config, grab=grab, auto_close_ms=auto_close_ms
    )

    def report_callback_exception(exc: type[BaseException], value: BaseException, tb: Any) -> None:
        log("".join(traceback.format_exception(exc, value, tb)))
        app._abort("ui_error")

    root.report_callback_exception = report_callback_exception

    def on_signal(_signum: int, _frame: Any) -> None:
        app.done = True
        try:
            root.grab_release()
        except tk.TclError:
            pass
        try:
            root.destroy()
        except tk.TclError:
            pass

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    try:
        root.mainloop()
    except Exception:
        log(tail(traceback.format_exc()))
        return 1
    return 0
