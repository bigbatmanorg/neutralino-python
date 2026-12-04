"""Multi-window file manager over one root folder, using the native filesystem API.

usage: python app.py ROOT_FOLDER
Each folder opens in its own window; create / rename / delete go through app.native.filesystem.
"""

from __future__ import annotations

import datetime as dt
import logging
import os
import sys
import threading

from neutralino import NativeError, ui

ROOT = os.path.realpath(sys.argv[1]) if len(sys.argv) > 1 else os.path.realpath(os.getcwd())
MAX_ENTRIES = 300
ROUTES = [
    "filesystem.readDirectory", "filesystem.getStats", "filesystem.writeFile",
    "filesystem.createDirectory", "filesystem.move", "filesystem.remove",
]

app = ui.Application(
    title=f"File Manager - {os.path.basename(ROOT) or ROOT}",
    width=760, height=560,
    profile="custom", native_allow_list=[*ui.profile_routes("restricted"), *ROUTES],
    app_id="cleanroom.filemanager",
)
def fs():
    return app.native.filesystem  # only valid once the app runs


log = logging.getLogger("fm")
logging.basicConfig(filename=str(app.paths.log_dir / "fm.log"), level=logging.INFO, format="%(message)s")
views: dict[str, "View"] = {}  # window id -> view, so every window showing a folder refreshes
views_lock = threading.Lock()


def inside_root(path: str) -> bool:
    real = os.path.realpath(path)
    return real == ROOT or real.startswith(ROOT + os.sep)


def valid_name(name: str) -> str | None:
    if not name or name in (".", ".."):
        return "Enter a name"
    if "/" in name or "\\" in name or "\0" in name:
        return "No path separators"
    if len(name) > 100:
        return "At most 100 characters"
    return None


class View:
    def __init__(self, window_id: str, path: str) -> None:
        self.window_id, self.path = window_id, path
        self.table: ui.DataTable | None = None
        self.status: ui.Text | None = None

    def rows(self) -> list[dict]:
        out = []
        for e in sorted(fs().read_directory(self.path), key=lambda e: (e["type"] != "DIRECTORY", e["entry"].lower())):
            if e["entry"] in (".", "..") or len(out) >= MAX_ENTRIES:
                continue
            try:
                st = fs().get_stats(e["path"])
            except NativeError:
                continue  # vanished meanwhile
            out.append({
                "name": e["entry"],
                "kind": "folder" if e["type"] == "DIRECTORY" else "file",
                "size": st["size"] if e["type"] != "DIRECTORY" else None,
                "modified": dt.datetime.fromtimestamp(st["modifiedAt"] / 1000).strftime("%Y-%m-%d %H:%M:%S"),
            })
        return out

    def refresh(self) -> None:
        if self.table is not None and not self.table.disposed:
            rows = self.rows()
            self.table.update(rows=rows)
            log.info("listed %s window=%s entries=%d", self.path, self.window_id, len(rows))

    def say(self, text: str, color: str = "dimmed") -> None:
        if self.status is not None:
            self.status.update(text=text, c=color)

    def child(self, name: str) -> str:
        return os.path.join(self.path, name)


def refresh_all(path: str) -> None:
    with views_lock:
        targets = [v for v in views.values() if v.path == path]
    for v in targets:
        try:
            v.refresh()
        except Exception:  # noqa: BLE001 - a closed window must not break the others
            log.exception("refresh failed")


def build(path: str) -> None:
    win = ui.current_window()
    view = View(win.id, path)
    with views_lock:
        views[win.id] = view
    # the page reports its environment when it has loaded: the only page-originated "ready" signal
    win.on_environment_change(lambda ev: log.info("page ready window=%s", win.id))

    def created(ev: ui.SubmitEvent) -> None:
        name, kind = str(ev.values["name"]).strip(), ev.values["kind"]
        err = valid_name(name)
        target = view.child(name)
        if not err and os.path.lexists(target):
            err = "Already exists"
        if err:
            form.set_errors({"name": err})
            return
        try:
            if kind == "folder":
                fs().create_directory(target)
            else:
                fs().write_file(target, "")
        except NativeError as e:
            view.say(f"Create failed: {e.code}", "red")
            return
        log.info("created %s", target)
        form.reset()
        view.say(f"Created {name}", "green")
        refresh_all(path)

    def edited(ev: ui.TableEvent) -> None:  # inline edit of the name column = rename
        old, new = str(ev.keys[0]), str(ev.value).strip()
        err = valid_name(new)
        if err or os.path.lexists(view.child(new)):
            view.say(err or "Already exists", "red")
            view.refresh()
            return
        try:
            fs().move(view.child(old), view.child(new))
        except NativeError as e:
            view.say(f"Rename failed: {e.code}", "red")
            view.refresh()
            return
        log.info("renamed %s -> %s", old, new)
        view.say(f"Renamed {old} to {new}", "green")
        refresh_all(path)

    def acted(ev: ui.RowActionEvent) -> None:
        name = str(ev.key)
        target = view.child(name)
        if err := valid_name(name):
            view.say(err, "red")
            return
        if ev.action == "open":
            if not inside_root(target) or not os.path.isdir(target):
                view.say("Not a folder inside the root", "red")
                return
            w = app.window("/folder", title=f"Folder: {name}", width=640, height=460)
            if w is not None:
                w.state["path"] = os.path.realpath(target)
                log.info("opened window for %s", target)
        elif ev.action == "delete":
            try:
                fs().remove(target)
            except NativeError as e:
                view.say(f"Delete failed: {e.code}", "red")
                return
            log.info("deleted %s", target)
            view.say(f"Deleted {name}", "green")
            refresh_all(path)

    with ui.Stack(gap="sm", p="md"):
        ui.Title(os.path.basename(path) or path, order=4)
        ui.Text(path, size="xs", dimmed=True)
        with ui.Form(on_submit=created) as form:
            with ui.Group(align="flex-start", gap="sm"):
                ui.TextInput(name="name", placeholder="new name", aria_label="New name", required=True)
                ui.Select(name="kind", data=["file", "folder"], value="file", allow_deselect=False, styles={"width": "110px"})
                ui.Button("Create", type="submit")
        view.status = ui.Text("Ready", size="sm")
        view.table = ui.DataTable(
            columns=[
                ui.Column("name", "Name", editable=True).to_json(),
                ui.Column("kind", "Kind").to_json(),
                ui.Column("size", "Size", kind="number", align="right").to_json(),
                ui.Column("modified", "Modified").to_json(),
            ],
            row_actions=[
                ui.RowAction("open", "Open", variant="light").to_json(),
                ui.RowAction("delete", "Delete", color="red", confirm="Delete {name}?").to_json(),
            ],
            rows=[],
            row_key="name",
            empty_text="Empty folder",
            on_cell_edit=edited,
            on_row_action=acted,
        )
    # page builders run on the event-loop thread, where blocking native calls are refused
    threading.Thread(target=view.refresh, daemon=True).start()


@app.page("/")
def home() -> None:
    build(ROOT)


@app.page("/folder")
def folder() -> None:
    p = ui.current_window().state.get("path")
    if not isinstance(p, str) or not inside_root(p):
        ui.Text("No folder given")
        return
    build(p)


@app.on_error
def _handler_error(window, exc: Exception) -> None:
    log.error("handler error: %r", exc)


if __name__ == "__main__":
    app.run()
