# Editor: rich-text documents, highlighted code and Markdown with live preview, saved as files

A `neutralino.ui` app over one folder of files. Opening a file picks its editor:
`ui.RichTextEditor` for `.html` documents, `ui.MarkdownEditor` (split view, sanitised live
preview) for `.md`, `ui.CodeEditor` (CodeMirror, bundled and offline) for `.py`, `.js` and
`.json`. "Save" or Ctrl+S writes the file atomically; JSON is parsed first and refused when
invalid. "New file" checks the name and extension in Python. Only Python touches the disk,
and only inside the folder. Pure Python, no Node.js.

## Run

```sh
neutralino runtime install        # once: the pinned Neutralino runtime
python app.py                     # a temporary folder with four sample files
python app.py ~/notes             # or: your own folder (created when missing)
```

## Build

```sh
neutralino build                  # portable app in dist/<folder name>/, start it with run.sh
```

## Expected output

A window titled `Editor`: `Open file` (with `config.json`, `letter.html`, `notes.md`,
`script.py` in the sample folder), `New file`, the folder path and `No file open`.
Opening `notes.md` shows the Markdown source beside its preview (`Release notes`);
`script.py` opens highlighted Python; saving prints `saved script.py (… bytes)`; saving
`{` into `config.json` prints `not saved: not valid JSON: …`.

## Test

From the installed wheel: `tests/integration/test_examples_installed.py` (window, file list
and opening the Markdown file).
