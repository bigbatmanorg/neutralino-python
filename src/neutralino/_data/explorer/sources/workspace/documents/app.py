"""Workspace documents: a file browser with uploads, and a versioned rich-text editor.

Run: uv run python examples/workspace/documents/app.py

Two tabs (``ui.blocks.Header`` as a tab bar). **Files**: a folder picker with counts, a
``ui.FilterPanel`` (name search, type chips) and a server-paged ``ui.DataTable`` whose
sorting, filtering and sizes are computed in Python from sqlite; ``ui.blocks.UploadPanel``
validates dropped or chosen files (type, size, safe name) and Python stores the bytes in
the app's own upload folder and adds a row; delete asks first and removes the stored copy.
**Editor**: ``ui.RichTextEditor`` loads a document, Python sanitizes the HTML with an
allow-list and keeps a version history in sqlite (unchanged saves create no version,
restoring appends a new one); two versions are compared in a ``ui.DiffViewer`` with one
block per line. Uploaded files exist only in the upload folder (they are not downloadable)
and nothing renders raw file data as HTML. The app's fixed "now" is 2026-12-04.
"""

from __future__ import annotations

import hashlib
import html
import re
import sqlite3
import tempfile
import threading
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from neutralino import ui

NOW = "2026-12-04 08:00"
TYPES = ["pdf", "docx", "xlsx", "png", "csv", "txt", "md"]
SORTS = {"name", "type", "size", "modified"}
MAX_SIZE = 5 * 1024 * 1024
FOLDERS = ["/docs", "/images", "/reports"]
SEED_FILES = [
    ("Project plan.docx", "docx", 48_200, "/docs", "2026-11-20 10:15"),
    ("Meeting notes.txt", "txt", 2_300, "/docs", "2026-12-01 16:40"),
    ("Style guide.pdf", "pdf", 1_250_000, "/docs", "2026-10-02 09:00"),
    ("Logo.png", "png", 18_900, "/images", "2026-09-14 12:00"),
    ("Banner.png", "png", 204_000, "/images", "2026-11-05 08:30"),
    ("Q3 summary.pdf", "pdf", 640_000, "/reports", "2026-10-15 14:00"),
    ("Q3 numbers.xlsx", "xlsx", 91_000, "/reports", "2026-10-15 13:20"),
    ("Customers.csv", "csv", 33_400, "/reports", "2026-11-28 11:11"),
]
SEED_ARTICLES = [
    ("Release plan", "Planning",
     "Scope and dates for the 2.4 release.\n\nOwners confirm by Friday."),
    ("Onboarding guide", "Guides", "Welcome to the team.\n\nFirst week: set up your tools."),
    ("Incident review", "Reports", "What happened on 12 November.\n\nWhat we change."),
]  # fmt: skip

ALLOWED = {"p", "br", "hr", "h1", "h2", "h3", "h4", "strong", "b", "em", "i", "u", "s", "code",
           "pre", "blockquote", "ul", "ol", "li", "a", "mark", "sub", "sup"}  # fmt: skip
VOID = {"br", "hr"}
DROP = {"script", "style", "iframe", "object", "template", "noscript"}
SAFE_URL = re.compile(r"^(https?://|mailto:|/|#)", re.I)


class Invalid(Exception):
    """Bad input: ``fields`` maps a field to its message."""

    def __init__(self, fields: dict[str, str]) -> None:
        super().__init__("; ".join(fields.values()))
        self.fields = fields


class _Sanitizer(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.stack: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in DROP:
            self.skip += 1
        if self.skip or tag not in ALLOWED:
            return
        if tag == "a":
            href = next((v for k, v in attrs if k == "href" and v), "") or ""
            href = href.strip()
            if SAFE_URL.match(href):
                esc = html.escape(href, quote=True)
                self.out.append(f'<a href="{esc}" rel="noopener noreferrer" target="_blank">')
            else:
                self.out.append("<a>")
            self.stack.append(tag)
        elif tag in VOID:
            self.out.append(f"<{tag}>")
        else:
            self.out.append(f"<{tag}>")
            self.stack.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag in DROP:
            self.skip = max(0, self.skip - 1)
            return
        if self.skip or tag not in ALLOWED or tag in VOID or tag not in self.stack:
            return
        while self.stack:
            top = self.stack.pop()
            self.out.append(f"</{top}>")
            if top == tag:
                break

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.out.append(html.escape(data, quote=False))


def sanitize(raw: str) -> str:
    """Keep only allow-listed tags and safe link targets; everything else is dropped or escaped."""
    s = _Sanitizer()
    s.feed(raw)
    s.close()
    while s.stack:
        s.out.append(f"</{s.stack.pop()}>")
    return "".join(s.out)


def to_lines(safe_html: str) -> str:
    """One block element per line, so the diff view compares paragraphs."""
    return re.sub(r"(</(p|h[1-4]|li|ul|ol|blockquote|pre)>)", r"\1\n", safe_html).strip()


def safe_name(name: str) -> str:
    base = re.sub(r"[^A-Za-z0-9._ -]", "_", Path(name.replace("\\", "/")).name).strip(". ")
    return base[:120] or "upload"


def human(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB"):
        if size < 1024:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def text(v: object) -> str:
    return v if isinstance(v, str) else ""


class Store:
    """Files, documents and versions in one sqlite file; uploaded bytes in ``uploads``."""

    def __init__(self, path: Path, seed: bool = True) -> None:
        self.uploads = path.parent / "uploads"
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock, self._db:
            self._db.executescript(
                "CREATE TABLE IF NOT EXISTS files (id INTEGER PRIMARY KEY, name TEXT NOT NULL,"
                " type TEXT NOT NULL, size INTEGER NOT NULL, folder TEXT NOT NULL,"
                " modified TEXT NOT NULL, stored TEXT);"
                "CREATE TABLE IF NOT EXISTS articles (id INTEGER PRIMARY KEY, title TEXT NOT NULL,"
                " category TEXT NOT NULL, body TEXT NOT NULL);"
                "CREATE TABLE IF NOT EXISTS versions (article_id INTEGER NOT NULL,"
                " idx INTEGER NOT NULL,"
                " html TEXT NOT NULL, saved TEXT NOT NULL, note TEXT NOT NULL,"
                " PRIMARY KEY (article_id, idx));"
            )
            if seed and not self._db.execute("SELECT 1 FROM files").fetchone():
                self._db.executemany(
                    "INSERT INTO files (name, type, size, folder, modified) VALUES (?,?,?,?,?)",
                    SEED_FILES,
                )
                self._db.executemany(
                    "INSERT INTO articles (title, category, body) VALUES (?,?,?)", SEED_ARTICLES
                )

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # --------------------------------------------------------------- files
    def folders(self) -> list[tuple[str, int]]:
        """(folder, count) for every folder, ``""`` standing for all files."""
        with self._lock:
            counts = dict(self._db.execute("SELECT folder, COUNT(*) FROM files GROUP BY folder"))
        return [("", sum(counts.values()))] + [(f, int(counts.get(f, 0))) for f in FOLDERS]

    def page(self, folder: str, search: str, types: list[str], q: ui.TableQuery) -> ui.TablePage:
        where: list[str] = ["1=1"]
        args: list[Any] = []
        if folder:
            where.append("folder = ?")
            args.append(folder)
        if search.strip():
            where.append("name LIKE ? ESCAPE '\\'")
            like = search.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            args.append(f"%{like}%")
        if types:
            where.append(f"type IN ({','.join('?' * len(types))})")
            args += types
        col = q.sort if q.sort in SORTS else "name"
        order = f"{col} COLLATE NOCASE {'DESC' if q.direction == 'desc' else 'ASC'}, id"
        limit = max(1, min(int(q.limit), 200))
        clause = " AND ".join(where)
        with self._lock:
            rows = self._db.execute(
                f"SELECT * FROM files WHERE {clause} ORDER BY {order} LIMIT ? OFFSET ?",
                [*args, limit, max(0, int(q.offset))],
            ).fetchall()
            total = int(
                self._db.execute(f"SELECT COUNT(*) FROM files WHERE {clause}", args).fetchone()[0]
            )
        return ui.TablePage(
            rows=[
                {"id": r["id"], "name": r["name"], "type": r["type"], "size": human(r["size"]),
                 "folder": r["folder"], "modified": r["modified"]}
                for r in rows
            ],
            total=total,
        )  # fmt: skip

    def file(self, file_id: int) -> dict[str, Any] | None:
        with self._lock:
            r = self._db.execute("SELECT * FROM files WHERE id=?", (file_id,)).fetchone()
        return dict(r) if r else None

    def total_size(self) -> int:
        with self._lock:
            return int(self._db.execute("SELECT COALESCE(SUM(size), 0) FROM files").fetchone()[0])

    def add_upload(self, name: str, content: bytes, folder: str) -> int:
        """Store an uploaded file (bytes in the upload folder, a row in ``files``)."""
        safe = safe_name(name)
        ext = safe.rsplit(".", 1)[-1].lower() if "." in safe else ""
        if folder not in FOLDERS:
            raise Invalid({"folder": "Unknown folder"})
        if ext not in TYPES:
            raise Invalid({"name": f"Type .{ext} is not accepted"})
        if len(content) > MAX_SIZE:
            raise Invalid({"size": "File is too large"})
        self.uploads.mkdir(parents=True, exist_ok=True)
        target = self.uploads / f"{hashlib.sha256(content).hexdigest()[:8]}-{safe}"
        target.write_bytes(content)
        with self._lock, self._db:
            cur = self._db.execute(
                "INSERT INTO files (name, type, size, folder, modified, stored)"
                " VALUES (?,?,?,?,?,?)",
                (safe, ext, len(content), folder, NOW, str(target)),
            )
            return int(cur.lastrowid or 0)

    def delete_file(self, file_id: int) -> bool:
        with self._lock, self._db:
            row = self._db.execute("SELECT stored FROM files WHERE id=?", (file_id,)).fetchone()
            if row is None:
                return False
            self._db.execute("DELETE FROM files WHERE id=?", (file_id,))
        if row["stored"]:
            Path(row["stored"]).unlink(missing_ok=True)
        return True

    # ----------------------------------------------------------- documents
    def documents(self) -> list[tuple[int, str]]:
        with self._lock:
            return [
                (r["id"], r["title"])
                for r in self._db.execute("SELECT * FROM articles ORDER BY id")
            ]

    def history(self, article_id: int) -> list[dict[str, Any]]:
        """The versions (index 0 = the original, made from the article on first use)."""
        with self._lock, self._db:
            a = self._db.execute("SELECT * FROM articles WHERE id=?", (article_id,)).fetchone()
            if a is None:
                raise Invalid({"document": "Document not found"})
            if not self._db.execute(
                "SELECT 1 FROM versions WHERE article_id=?", (article_id,)
            ).fetchone():
                paras = "".join(
                    f"<p>{html.escape(p)}</p>" for p in a["body"].split("\n\n") if p.strip()
                )
                original = f"<h2>{html.escape(a['title'])}</h2>{paras}"
                self._db.execute(
                    "INSERT INTO versions VALUES (?,?,?,?,?)",
                    (article_id, 0, original, NOW, "Original"),
                )
            rows = self._db.execute(
                "SELECT * FROM versions WHERE article_id=? ORDER BY idx", (article_id,)
            ).fetchall()
        return [dict(r) for r in rows]

    def save(self, article_id: int, raw_html: str, note: str = "") -> int | None:
        """Sanitize and store a new version; ``None`` when nothing changed."""
        hist = self.history(article_id)
        if len(raw_html) > 200_000:
            raise Invalid({"html": "Document is too large (200 KB max)"})
        if len(note) > 80:
            raise Invalid({"note": "At most 80 characters"})
        safe = sanitize(raw_html)
        if not re.sub(r"<[^>]*>", "", safe).strip():
            raise Invalid({"html": "Write something first"})
        if safe == hist[-1]["html"]:
            return None
        return self._append(article_id, hist, safe, note.strip() or f"Version {len(hist)}")

    def restore(self, article_id: int, index: int) -> int:
        hist = self.history(article_id)
        if not 0 <= index < len(hist):
            raise Invalid({"version": "Unknown version"})
        return self._append(article_id, hist, hist[index]["html"], f"Restored version {index}")

    def _append(self, article_id: int, hist: list[dict[str, Any]], safe: str, note: str) -> int:
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO versions VALUES (?,?,?,?,?)", (article_id, len(hist), safe, NOW, note)
            )
        return len(hist)


def build(app: ui.Application | ui.AsyncApplication, path: Path | None = None) -> dict[str, Any]:
    store = Store(path or Path(tempfile.mkdtemp(prefix="neutralino-documents-")) / "documents.db")
    state: dict[str, Any] = {"folder": "", "search": "", "types": [], "doc": None}

    def provider(q: ui.TableQuery) -> ui.TablePage:
        return store.page(state["folder"], state["search"], state["types"], q)

    def refresh_files() -> None:
        table.refresh()
        folder_pick.update(
            data=[
                {"value": f or "all", "label": f"{f.strip('/') or 'All files'} ({n})"}
                for f, n in store.folders()
            ]
        )
        stats.set_items([
            ui.blocks.StatItem("files", "Files", store.folders()[0][1]),
            ui.blocks.StatItem("size", "Total size (KB)", round(store.total_size() / 1024)),
        ])  # fmt: skip

    def filtered(ev: ui.FilterEvent) -> None:
        state["search"] = str(ev.values.get("q", ""))
        state["types"] = list(ev.values.get("types", []))
        table.refresh()

    def folder_changed(ev: ui.ChangeEvent[Any]) -> None:
        value = text(ev.value)
        state["folder"] = "" if value in ("", "all") else value
        table.refresh()

    def uploaded(ev: ui.blocks.UploadEvent) -> None:
        target = state["folder"] or "/docs"
        stored: list[str] = []
        failed = [f"{n}: {', '.join(r)}" for n, r in ev.rejected]
        for f in ev.files:
            try:
                store.add_upload(f.name, f.content, target)
                stored.append(f.name)
            except Invalid as err:
                failed.append(f"{f.name}: {err}")
        note.update(
            text="; ".join([f"uploaded {', '.join(stored)} to {target}"] * bool(stored) + failed)
        )
        refresh_files()

    def acted(ev: ui.RowActionEvent) -> None:
        if ev.action == "delete" and store.delete_file(int(ev.key)):
            note.update(text=f"deleted file {ev.key}")
            refresh_files()

    def show_tab(ev: ui.blocks.LinkEvent) -> None:
        files_panel.update(visible=ev.value == "files")
        editor_panel.update(visible=ev.value == "editor")

    # -------------------------------------------------------------- editor
    def load(ev: ui.ChangeEvent[Any]) -> None:
        if not isinstance(ev.value, str) or not ev.value:
            return
        state["doc"] = int(ev.value)
        hist = store.history(state["doc"])
        editor.update(value=hist[-1]["html"], error="")
        note_input.update(value="", error="")
        show_versions(f"Loaded version {len(hist) - 1}")

    def show_versions(message: str) -> None:
        hist = store.history(state["doc"])
        opts = [{"value": str(h["idx"]), "label": f"v{h['idx']} {h['note']}"} for h in hist]
        from_pick.update(data=opts, value=str(max(0, len(hist) - 2)))
        to_pick.update(data=opts, value=str(len(hist) - 1))
        compare()
        versions_text.update(text=f"{len(hist)} version{'' if len(hist) == 1 else 's'}")
        editor_note.update(text=message)

    def compare(*_: Any) -> None:
        if state["doc"] is None or not text(from_pick.value) or not text(to_pick.value):
            return
        hist = store.history(state["doc"])
        a, b = int(text(from_pick.value)), int(text(to_pick.value))
        diff.update(
            previous_value=to_lines(hist[a]["html"]), current_value=to_lines(hist[b]["html"])
        )

    def save_document() -> None:
        if state["doc"] is None:
            editor_note.update(text="not saved: open a document first")
            return
        try:
            new = store.save(state["doc"], text(editor.value), text(note_input.value))
        except Invalid as err:
            editor.update(error=err.fields.get("html", ""))
            note_input.update(error=err.fields.get("note", ""))
            editor_note.update(text=f"not saved: {err}")
            return
        editor.update(error="")
        note_input.update(error="")
        show_versions("no changes, no new version" if new is None else f"saved version {new}")

    def restore() -> None:
        if state["doc"] is None or not text(from_pick.value):
            return
        try:
            new = store.restore(state["doc"], int(text(from_pick.value)))
        except Invalid as err:
            editor_note.update(text=f"not restored: {err}")
            return
        editor.update(value=store.history(state["doc"])[new]["html"])
        show_versions(f"restored as version {new}")

    # ---------------------------------------------------------------- page
    columns = [
        ui.Column("name", "Name", sortable=True),
        ui.Column("type", "Type", sortable=True),
        ui.Column("size", "Size"),
        ui.Column("folder", "Folder"),
        ui.Column("modified", "Modified", sortable=True),
    ]
    with app.page("/"), ui.Stack(gap="sm"):
        header = ui.blocks.Header(
            "Documents",
            [ui.blocks.HeaderLink("files", "Files"), ui.blocks.HeaderLink("editor", "Editor")],
            variant="tabs",
            active="files",
            on_link=show_tab,
        )
        with ui.Stack(gap="sm") as files_panel:
            stats = ui.blocks.StatsGrid(
                [
                    ui.blocks.StatItem("files", "Files", 0),
                    ui.blocks.StatItem("size", "Total size (KB)", 0),
                ],
                cols=2,
            )
            folder_pick = ui.SegmentedControl(data=["all"], value="all", on_change=folder_changed)
            panel = ui.FilterPanel(
                [
                    ui.Filter("q", "Search", fields=["name"]),
                    ui.Filter("types", "Type", kind="chips", options=TYPES),
                ],
                on_change=filtered,
            )
            uploader = ui.blocks.UploadPanel(
                accept=[f".{t}" for t in TYPES], max_size=MAX_SIZE, max_files=5, on_upload=uploaded
            )
            note = ui.Text("", size="xs", dimmed=True)
            table = ui.DataTable(
                columns=[c.to_json() for c in columns],
                provider=provider,
                page_size=8,
                row_actions=[
                    ui.RowAction(
                        "delete", "Delete", color="red", confirm="Delete {name}?"
                    ).to_json()
                ],
                on_row_action=acted,
            )
        with ui.Stack(gap="sm", visible=False) as editor_panel:
            doc_pick = ui.Select(
                label="Document", placeholder="Open a document", on_change=load,
                data=[{"value": str(i), "label": t} for i, t in store.documents()],
            )  # fmt: skip
            editor = ui.RichTextEditor("", label="Content", min_height=160)
            note_input = ui.TextInput(label="Version note", placeholder="optional, 80 characters")
            with ui.Group():
                save_button = ui.Button("Save version", on_click=save_document)
                restore_button = ui.Button(
                    "Restore the 'from' version", variant="default", on_click=restore
                )
                versions_text = ui.Text("", size="sm", dimmed=True)
            editor_note = ui.Text("", size="xs", dimmed=True)
            with ui.Group(grow=True):
                from_pick = ui.Select(label="Compare from", data=[], on_change=compare)
                to_pick = ui.Select(label="to", data=[], on_change=compare)
            diff = ui.DiffViewer("", "")
    refresh_files()
    return {
        "store": store, "header": header, "files_panel": files_panel, "editor_panel": editor_panel,
        "stats": stats, "folder": folder_pick, "panel": panel, "uploader": uploader, "note": note,
        "table": table, "doc": doc_pick, "editor": editor, "note_input": note_input,
        "save": save_button, "restore": restore_button, "versions": versions_text,
        "editor_note": editor_note, "from": from_pick, "to": to_pick, "diff": diff,
        "provider": provider,
    }  # fmt: skip


def main() -> None:
    app = ui.Application(
        title="Documents", width=1000, height=820, profile="restricted",
        app_id="neutralino_workspace_documents",
    )  # fmt: skip
    build(app)
    app.run()


if __name__ == "__main__":
    main()
