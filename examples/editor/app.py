"""Editor: documents, code and Markdown in one window, saved as files in one folder.

Run: python app.py [FOLDER]      (without FOLDER: a temporary folder with sample files)

The file list on the left shows the folder's ``.html``, ``.md``, ``.py``, ``.js`` and
``.json`` files. Opening one picks the editor for its type: ``ui.RichTextEditor`` for
documents (HTML), ``ui.MarkdownEditor`` with a live, sanitised preview for Markdown and
``ui.CodeEditor`` with syntax highlighting for code. "Save" (or Ctrl+S in the code and
Markdown editors) writes the file atomically; JSON is parsed first and refused when it is
invalid. "New file" validates the name and the extension in Python. Only Python touches the
disk, and only inside the folder.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

from neutralino import ui

KINDS = {".html": "document", ".md": "markdown", ".py": "code", ".js": "code", ".json": "code"}
LANGUAGES = {".py": "python", ".js": "javascript", ".json": "json"}
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _-]{0,39}\.(html|md|py|js|json)$")
MAX_BYTES = 1024 * 1024
SAMPLES = {
    "letter.html": "<h2>Dear team</h2><p>The <strong>2.4 release</strong> ships on Friday.</p>",
    "notes.md": "# Release notes\n\n- faster startup\n- **new** editor\n\n[Docs](https://example.org)\n",
    "script.py": (
        'def greet(name: str) -> str:\n    return f"Hello {name}"\n\n\nprint(greet("editor"))\n'
    ),
    "config.json": '{\n  "theme": "dark",\n  "autosave": true\n}\n',
}


class Invalid(ValueError):
    """A request the folder refuses (the message is shown to the user)."""


class Folder:
    """The files of one directory; every name is checked before it touches the disk."""

    def __init__(self, root: Path) -> None:
        self.root = root
        root.mkdir(parents=True, exist_ok=True)

    def names(self) -> list[str]:
        return sorted(p.name for p in self.root.iterdir() if p.is_file() and NAME.fullmatch(p.name))

    def _path(self, name: str) -> Path:
        if not NAME.fullmatch(name):
            raise Invalid("use letters, digits, spaces, - or _ and .html, .md, .py, .js or .json")
        return self.root / name

    def read(self, name: str) -> str:
        path = self._path(name)
        if path.stat().st_size > MAX_BYTES:
            raise Invalid(f"{name} is larger than 1 MiB")
        return path.read_text(encoding="utf-8")

    def write(self, name: str, text: str) -> None:
        path = self._path(name)
        if len(text.encode("utf-8")) > MAX_BYTES:
            raise Invalid("the text is larger than 1 MiB")
        if path.suffix == ".json":
            try:
                json.loads(text)
            except ValueError as err:
                raise Invalid(f"not valid JSON: {err}") from None
        tmp = path.with_name(f".{path.name}.tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)

    def create(self, name: str) -> None:
        path = self._path(name.strip())
        if path.exists():
            raise Invalid(f"{path.name} exists already")
        self.write(path.name, "{}\n" if path.suffix == ".json" else "")


def seeded(root: Path | None) -> Folder:
    if root is not None:
        return Folder(root)
    folder = Folder(Path(tempfile.mkdtemp(prefix="neutralino-editor-")))
    for name, text in SAMPLES.items():
        folder.write(name, text)
    return folder


def build(app: ui.Application | ui.AsyncApplication, root: Path | None = None) -> dict[str, Any]:
    folder = seeded(root)
    state: dict[str, str | None] = {"open": None}

    def editor_for(name: str) -> ui.RichTextEditor | ui.MarkdownEditor | ui.CodeEditor:
        return {"document": document, "markdown": markdown, "code": code}[KINDS[Path(name).suffix]]

    def list_files() -> None:
        files.update(data=folder.names(), value=state["open"])

    def open_file(ev: ui.ChangeEvent[Any]) -> None:
        name = str(ev.value or "")
        if not name:
            return
        try:
            text = folder.read(name)
        except (Invalid, OSError) as err:
            status.update(text=f"cannot open {name}: {err}")
            return
        state["open"] = name
        kind = KINDS[Path(name).suffix]
        for comp in (document, markdown, code):
            comp.update(visible=comp is editor_for(name))
        if kind == "code":
            code.update(value=text, language=LANGUAGES[Path(name).suffix], error="")
        else:
            editor_for(name).update(value=text)
        heading.update(text=f"{name} ({kind})")
        save_button.update(disabled=False)
        status.update(text=f"opened {name}")

    def save(*_: Any) -> None:
        name = state["open"]
        if name is None:
            status.update(text="open a file first")
            return
        text = str(editor_for(name).value or "")
        try:
            folder.write(name, text)
        except (Invalid, OSError) as err:
            if editor_for(name) is code:
                code.update(error=str(err))
            status.update(text=f"not saved: {err}")
            return
        code.update(error="")
        status.update(text=f"saved {name} ({len(text.encode('utf-8'))} bytes)")

    def create(ev: ui.SubmitEvent) -> None:
        name = str(ev.values.get("new_name") or "").strip()
        try:
            folder.create(name)
        except (Invalid, OSError) as err:
            new_name.update(error=str(err))
            return
        new_name.update(value="", error="")
        state["open"] = name
        list_files()
        status.update(text=f"created {name}")

    with app.page("/"), ui.Group(align="flex-start", p="md", gap="lg", wrap="nowrap"):
        with ui.Stack(gap="sm", styles={"width": 240, "flexShrink": 0}):
            ui.Title("Editor", order=3)
            files = ui.Select(label="Open file", data=folder.names(), on_change=open_file,
                              placeholder="Choose a file")  # fmt: skip
            with ui.Form(on_submit=create) as new_form:
                new_name = ui.TextInput(name="new_name", label="New file",
                                        placeholder="draft.md")  # fmt: skip
                ui.Button("Create", type="submit", variant="light")
            ui.Text(f"Folder: {folder.root}", size="xs", dimmed=True)
        with ui.Stack(gap="sm", styles={"flex": 1, "minWidth": 0}):
            heading = ui.Text("No file open", fw=600)
            document = ui.RichTextEditor("", min_height=320, visible=False)
            markdown = ui.MarkdownEditor("", mode="split", height=360, visible=False,
                                         on_save=save)  # fmt: skip
            code = ui.CodeEditor("", language="plain", height=360, visible=False, on_save=save)
            with ui.Group():
                save_button = ui.Button("Save", disabled=True, on_click=save)
                status = ui.Text("", size="sm", dimmed=True)
    return {
        "folder": folder, "files": files, "new_form": new_form, "new_name": new_name,
        "heading": heading, "document": document, "markdown": markdown, "code": code,
        "save": save_button, "status": status, "state": state,
    }  # fmt: skip


def main(argv: list[str] | None = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    app = ui.AsyncApplication(
        title="Editor", width=1100, height=720, app_id="neutralino_example_editor",
        profile="restricted",
    )  # fmt: skip
    build(app, Path(args[0]).resolve() if args else None)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()
