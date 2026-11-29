# focus-ops (vendored)

focus-ops adds document exam sessions to this dwm build. The `dwm-sasheto`
package installs the app under `/usr/lib/focus-ops` and provides three commands:
`focus-ops`, `dwm-quiz`, and `dwm-lock-timeout`.

## Document sessions

`dwm-quiz FILE --exam 60m --grade 10m` starts a document session. The file can
also be passed with `--file`. Supported inputs: PDF, SVG, PNG/JPEG/WebP/BMP/GIF/
TIFF, DOC/DOCX/ODT/RTF, PPT/PPTX/ODP, XLS/XLSX/ODS, HTML, TXT, and Markdown.

Flags: `--exam`, `--grade`, `--dpi`, `--no-open-log`, `--log-template`,
`--dry-run`, `--no-inhibit`, `--no-grab`, `--reset`, and `--fail-locked`.

The document is rendered before the screen locks. Exam mode holds a global X11
grab with screensaver and DPMS disabled and logind idle inhibited. At the exam
deadline the grade phase starts automatically and adds a notes pane. There is no
early finish. Notes autosave every 10s and on Ctrl+S. At the grade deadline the
grab is released, `quiz-log.odt` is written, and the log opens in LibreOffice
Writer.

Use short timers while testing:

```sh
dwm-quiz ~/exams/quiz.pdf --exam 30s --grade 30s
```

## Limits

- X11 only. Wayland does not support the grab and lock behavior.
- PDFs need `poppler-utils`; office files and logs need LibreOffice; SVG needs
  Inkscape or ImageMagick. Missing tools produce a `DocumentError`.
- The grade phase cannot be ended early. Abort with hold-Esc (no log) or pick a
  shorter `--grade` before starting.
- Notes are saved to `grade_notes.txt`; the log is regenerated from that file.
- `dwm-quiz` finds `focus-ops` through `PATH`. The package installs both.
- focus-ops reads Anki data but does not write to it.

## Development

The source tree is separate from this repo. Point `FOCUS_OPS_SRC` at it, or use
the default sibling path. After changing focus-ops, refresh the vendored copy:

```sh
src=${FOCUS_OPS_SRC:-../focus-ops}
rm -rf vendor/focus-ops/focus_ops
cp -a "$src/focus_ops" vendor/focus-ops/
find vendor/focus-ops -type d -name __pycache__ -prune -exec rm -rf {} +
```

Check it:

```sh
diff -r --exclude='__pycache__' "$src/focus_ops" vendor/focus-ops/focus_ops
```

Tests are headless:

```sh
cd "$src"
python3 -m pytest -q
```
