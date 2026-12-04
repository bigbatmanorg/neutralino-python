"""Workspace inbox: messages and threads on sqlite, replies with mentions, live messages.

Run: uv run python examples/workspace/inbox/app.py

Left: the messages (unread marker, title, text) with an all / unread / mentions filter
whose counts come from Python, a search box and "Mark all read". Right: the thread of the
selected message (comments of the document it belongs to); opening a message marks it
read, "Mark unread" undoes that. The reply composer is a ``ui.Mentions`` field: typing
``@`` asks Python for matching users (``search`` event), the stored markup is
``@[Name](id)``, Python validates the ids and stores the plain ``@Name`` text, and an
``EmojiPickerPopover`` appends an emoji. "Start live messages" starts a worker thread
that adds a message and a comment every few seconds and shows an in-window
notification; every third one mentions you. Text is always rendered as text, never as
HTML. The native desktop notification of the reference is not part of this restricted
example (it needs a native route). The app's fixed "now" is 2026-12-04 08:00.
"""

from __future__ import annotations

import re
import sqlite3
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from neutralino import ui

ME = 1
NOW = "2026-12-04 08:00"
MAX_LEN = 500
FILTERS = ("all", "unread", "mentions")
MENTION_RE = re.compile(r"@\[([^\]]+)\]\((\d+)\)")  # Mentions markup: @[Name](id)
USERS = [("Ada Lovelace", "Engineering"), ("Grace Hopper", "Engineering"),
         ("Alan Turing", "Research"), ("Edsger Dijkstra", "Research"),
         ("Barbara Liskov", "Design")]  # fmt: skip
THREADS = ["Pricing page review", "Release 2.4 checklist", "Customer interview notes",
           "Invoice migration"]  # fmt: skip
# (title, text, read, created, thread, from user, mentions me)
MESSAGES = [
    ("Comment", "can you check the pricing copy?", 0, "2026-12-03 15:20", 1, 2, 1),
    ("Task assigned", "assigned you 'Fix login redirect'", 0, "2026-12-03 11:05", 2, 3, 0),
    ("Comment", "the checklist needs an owner for QA", 0, "2026-12-02 17:45", 2, 4, 1),
    ("Invitation", "invited you to the interview review", 1, "2026-12-02 09:30", 3, 5, 0),
    ("Reminder", "invoice migration freezes on Friday", 1, "2026-12-01 14:00", 4, 3, 0),
    ("Comment", "thanks, the numbers look right now", 1, "2026-11-30 10:10", 4, 2, 0),
]  # fmt: skip
COMMENTS = [
    (1, 2, "@Ada Lovelace can you check the pricing copy?", "2026-12-03 15:20"),
    (1, 1, "On it, I will send notes today.", "2026-12-03 16:02"),
    (2, 3, "Added the login redirect to the list.", "2026-12-03 11:05"),
    (2, 4, "@Ada Lovelace the checklist needs an owner for QA", "2026-12-02 17:45"),
    (3, 5, "Interview notes are in the shared folder.", "2026-12-02 09:30"),
    (4, 3, "Freeze is Friday, please finish your tables.", "2026-12-01 14:00"),
]  # fmt: skip
LIVE_TITLES = ["Comment", "New order", "Reminder", "Deployment done"]
LIVE_TEXT = ["Can you take a look when you have a minute?", "This is ready for review.",
             "I added the numbers to the sheet.", "Shall we move this to Friday?"]  # fmt: skip


class Invalid(Exception):
    """Bad input: ``fields`` maps a field to its message."""

    def __init__(self, fields: dict[str, str]) -> None:
        super().__init__("; ".join(fields.values()))
        self.fields = fields


def validate_reply(body: str, user_ids: set[int]) -> tuple[str, list[int]]:
    """(plain text, mentioned ids) of a composer value, or ``Invalid``."""
    text = body.strip()
    plain = MENTION_RE.sub(lambda m: "@" + m.group(1), text)
    if not plain:
        raise Invalid({"body": "Write something first"})
    if len(plain) > MAX_LEN:
        raise Invalid({"body": f"At most {MAX_LEN} characters (now {len(plain)})"})
    ids = list(dict.fromkeys(int(m.group(2)) for m in MENTION_RE.finditer(text)))
    for i in ids:
        if i not in user_ids:
            raise Invalid({"body": f"Unknown user in mention (id {i})"})
    return plain, ids


class Store:
    """Users, messages and comments in one sqlite file, one connection, one lock."""

    def __init__(self, path: Path, seed: bool = True) -> None:
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock, self._db:
            self._db.executescript(
                "CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, name TEXT NOT NULL,"
                " department TEXT NOT NULL);"
                "CREATE TABLE IF NOT EXISTS threads (id INTEGER PRIMARY KEY, title TEXT NOT NULL);"
                "CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY, title TEXT NOT NULL,"
                " message TEXT NOT NULL, read INTEGER NOT NULL, created TEXT NOT NULL,"
                " thread_id INTEGER NOT NULL, mention INTEGER NOT NULL);"
                "CREATE TABLE IF NOT EXISTS comments (id INTEGER PRIMARY KEY,"
                " thread_id INTEGER NOT NULL, author_id INTEGER NOT NULL, body TEXT NOT NULL,"
                " created TEXT NOT NULL);"
            )
            if seed and not self._db.execute("SELECT 1 FROM users").fetchone():
                self._db.executemany("INSERT INTO users (name, department) VALUES (?,?)", USERS)
                self._db.executemany(
                    "INSERT INTO threads (title) VALUES (?)", [(t,) for t in THREADS]
                )
                for title, text, read, created, thread, who, mention in MESSAGES:
                    name = USERS[who - 1][0]
                    self._db.execute(
                        "INSERT INTO messages (title, message, read, created, thread_id, mention)"
                        " VALUES (?,?,?,?,?,?)",
                        (title, f"{name}: {text}", read, created, thread, mention),
                    )
                self._db.executemany(
                    "INSERT INTO comments (thread_id, author_id, body, created) VALUES (?,?,?,?)",
                    COMMENTS,
                )

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def users(self) -> dict[int, str]:
        with self._lock:
            return {r["id"]: r["name"] for r in self._db.execute("SELECT * FROM users ORDER BY id")}

    def search_users(self, query: str, limit: int = 6) -> list[dict[str, str]]:
        q = query.strip().lower()
        return [
            {"id": str(i), "display": n} for i, n in self.users().items() if not q or q in n.lower()
        ][:limit]

    def counts(self) -> dict[str, int]:
        with self._lock:
            r = self._db.execute(
                "SELECT COUNT(*), COALESCE(SUM(1 - read), 0), COALESCE(SUM(mention), 0)"
                " FROM messages"
            ).fetchone()
        return {"all": r[0], "unread": int(r[1]), "mentions": int(r[2])}

    def messages(self, flt: str = "all", search: str = "") -> list[dict[str, Any]]:
        """Messages newest first, filtered by ``all`` / ``unread`` / ``mentions`` and text."""
        if flt not in FILTERS:
            raise Invalid({"filter": "Unknown filter"})
        q = search.strip().lower()
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM messages ORDER BY created DESC, id DESC"
            ).fetchall()
        return [
            dict(r)
            for r in rows
            if (
                flt == "all"
                or (flt == "unread" and not r["read"])
                or (flt == "mentions" and r["mention"])
            )
            and (not q or q in r["title"].lower() or q in r["message"].lower())
        ]

    def message(self, message_id: int) -> dict[str, Any] | None:
        with self._lock:
            r = self._db.execute("SELECT * FROM messages WHERE id=?", (message_id,)).fetchone()
        return dict(r) if r else None

    def set_read(self, message_id: int, read: bool) -> None:
        with self._lock, self._db:
            if not self._db.execute(
                "UPDATE messages SET read=? WHERE id=?", (int(read), message_id)
            ).rowcount:
                raise Invalid({"message": "Message not found"})

    def mark_all_read(self) -> None:
        with self._lock, self._db:
            self._db.execute("UPDATE messages SET read=1")

    def thread(self, thread_id: int) -> tuple[str, list[dict[str, Any]]]:
        with self._lock:
            t = self._db.execute("SELECT title FROM threads WHERE id=?", (thread_id,)).fetchone()
            rows = self._db.execute(
                "SELECT c.*, u.name AS author FROM comments c JOIN users u ON u.id = c.author_id"
                " WHERE c.thread_id=? ORDER BY c.created, c.id", (thread_id,),
            ).fetchall()  # fmt: skip
        if t is None:
            raise Invalid({"thread": "Thread not found"})
        return t["title"], [dict(r) for r in rows][-30:]

    def reply(self, thread_id: int, body: str) -> tuple[int, list[str]]:
        """Post a reply as ``ME``; returns (comment id, names mentioned)."""
        plain, ids = validate_reply(body, set(self.users()))
        self.thread(thread_id)
        with self._lock, self._db:
            cur = self._db.execute(
                "INSERT INTO comments (thread_id, author_id, body, created) VALUES (?,?,?,?)",
                (thread_id, ME, plain, NOW),
            )
        names = self.users()
        return int(cur.lastrowid or 0), [names[i] for i in ids]

    def add_live(self, n: int) -> int:
        """The n-th live message (and a matching comment); every third mentions ``ME``."""
        others = [i for i in self.users() if i != ME]
        author = others[n % len(others)]
        name = self.users()[author]
        thread = n % len(THREADS) + 1
        mention = n % 3 == 0
        text = LIVE_TEXT[n % len(LIVE_TEXT)]
        body = f"@{self.users()[ME]} {text}" if mention else text
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO comments (thread_id, author_id, body, created) VALUES (?,?,?,?)",
                (thread, author, body, NOW),
            )
            cur = self._db.execute(
                "INSERT INTO messages (title, message, read, created, thread_id, mention)"
                " VALUES (?,?,0,?,?,?)",
                ("Comment" if mention else LIVE_TITLES[n % len(LIVE_TITLES)], f"{name}: {body}",
                 f"2026-12-04 08:{n % 60:02d}", thread, int(mention)),
            )  # fmt: skip
            return int(cur.lastrowid or 0)


class Live:
    """A worker thread adding a live message every ``interval`` seconds (``limit`` 0: no end)."""

    def __init__(
        self, store: Store, interval: float, limit: int, on_message: Callable[[int], None]
    ) -> None:
        self.store, self.interval, self.limit, self.on_message = store, interval, limit, on_message
        self.sent = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self.sent = 0
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(5)

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            self.sent += 1
            self.on_message(self.store.add_live(self.sent))
            if self.limit and self.sent >= self.limit:
                break


def build(
    app: ui.Application | ui.AsyncApplication, path: Path | None = None,
    interval: float = 4.0, limit: int = 0,
) -> dict[str, Any]:  # fmt: skip
    store = Store(path or Path(tempfile.mkdtemp(prefix="neutralino-inbox-")) / "inbox.db")
    state: dict[str, Any] = {"filter": "all", "search": "", "open": None}
    searches: list[str] = []  # the @ queries Python answered

    def refresh() -> None:
        counts = store.counts()
        filter_pick.update(data=[{"value": f, "label": f"{f} ({counts[f]})"} for f in FILTERS])
        rows = store.messages(state["filter"], state["search"])
        table.update(
            rows=[
                {"id": m["id"], "unread": "" if m["read"] else "*", "title": m["title"],
                 "message": m["message"], "created": m["created"]}
                for m in rows
            ]
        )  # fmt: skip
        summary.update(text=f"{len(rows)} shown, {counts['unread']} unread")

    def open_message(ev: ui.TableEvent) -> None:
        message_id = int(ev.keys[0])
        m = store.message(message_id)
        if m is None:
            return
        store.set_read(message_id, True)
        state["open"] = m
        thread_title, comments = store.thread(m["thread_id"])
        heading.update(text=f"{m['title']}: {thread_title}")
        thread.update(
            markdown="\n\n".join(
                f"**{c['author']}** ({c['created']})  \n{_escape(c['body'])}" for c in comments
            )
        )
        unread_button.update(visible=True)
        refresh()

    def toggle_unread() -> None:
        m = state["open"]
        if m is None:
            return
        store.set_read(m["id"], False)
        status.update(text=f"marked message {m['id']} unread")
        refresh()

    def set_filter(ev: ui.ChangeEvent[Any]) -> None:
        if isinstance(ev.value, str):
            state["filter"] = ev.value
            refresh()

    def set_search(ev: ui.ChangeEvent[Any]) -> None:
        state["search"] = ev.value if isinstance(ev.value, str) else ""
        refresh()

    def read_all() -> None:
        store.mark_all_read()
        status.update(text="all messages marked read")
        refresh()

    def suggest(ev: ui.Event) -> None:
        payload: Any = ev.payload.get("value")
        query = (
            str(cast("dict[str, Any]", payload).get("query", ""))
            if isinstance(payload, dict)
            else ""
        )
        searches.append(query)
        composer.update(triggers=[{"trigger": "@", "data": store.search_users(query)}])

    def send() -> None:
        m = state["open"]
        if m is None:
            composer.update(error="Open a message first")
            return
        try:
            _, mentioned = store.reply(
                m["thread_id"], composer.value if isinstance(composer.value, str) else ""
            )
        except Invalid as err:
            composer.update(error=err.fields.get("body", str(err)))
            status.update(text=f"not sent: {err}")
            return
        composer.update(value="", error="")
        status.update(
            text="reply sent" + (f", mentioned {', '.join(mentioned)}" if mentioned else "")
        )
        _, comments = store.thread(m["thread_id"])
        thread.update(
            markdown="\n\n".join(
                f"**{c['author']}** ({c['created']})  \n{_escape(c['body'])}" for c in comments
            )
        )

    def add_emoji(ev: ui.EmojiEvent) -> None:
        composer.update(
            value=(composer.value if isinstance(composer.value, str) else "") + ev.emoji
        )

    def incoming(message_id: int) -> None:
        m = store.message(message_id)
        status.update(text=f"new message {message_id}")
        refresh()
        if m is not None:
            app.main_window.notify(m["message"], title=m["title"])

    live = Live(store, interval, limit, incoming)

    def toggle_live() -> None:
        if live.running:
            live.stop()
            live_button.update(label="Start live messages")
        else:
            live.start()
            live_button.update(label="Stop live messages")

    # ---------------------------------------------------------------- page
    columns = [
        ui.Column("unread", "", width=24),
        ui.Column("title", "Title"),
        ui.Column("message", "Message"),
        ui.Column("created", "When"),
    ]
    with app.page("/"), ui.Group(align="flex-start", wrap="nowrap", gap="md"):
        with ui.Stack(gap="xs", styles={"width": 520}):
            ui.Title("Inbox", order=3)
            filter_pick = ui.SegmentedControl(data=list(FILTERS), value="all", on_change=set_filter)
            search = ui.SearchInput(placeholder="Search messages", on_change=set_search)
            with ui.Group(gap="xs"):
                read_button = ui.Button("Mark all read", variant="default", on_click=read_all)
                live_button = ui.Button(
                    "Start live messages", variant="light", on_click=toggle_live
                )
            summary = ui.Text("", size="sm", dimmed=True)
            table = ui.DataTable(
                columns=[c.to_json() for c in columns], rows=[], row_key="id", page_size=8,
                empty_text="No messages", on_row_click=open_message,
            )  # fmt: skip
        with ui.Stack(gap="xs", styles={"width": 480}):
            heading = ui.Title("Select a message", order=4)
            unread_button = ui.Button("Mark unread", variant="default", visible=False,
                                      on_click=toggle_unread)  # fmt: skip
            thread = ui.Markdown("")
            composer = ui.Mentions(
                label="Reply", placeholder="Write a reply, @ mentions a person",
                triggers=[{"trigger": "@", "data": store.search_users("")}],
                on_search=suggest,
            )  # fmt: skip
            with ui.Group(gap="xs"):
                send_button = ui.Button("Send", on_click=send)
                with ui.EmojiPickerPopover(on_select=add_emoji) as emoji:
                    emoji_button = ui.Button("Emoji", variant="default")
            status = ui.Text("", size="xs", dimmed=True)
    refresh()
    return {
        "store": store, "live": live, "searches": searches, "filter": filter_pick,
        "search": search, "read": read_button,
        "live_button": live_button, "summary": summary, "table": table, "heading": heading,
        "unread": unread_button, "thread": thread, "composer": composer, "send": send_button,
        "emoji": emoji, "emoji_button": emoji_button, "status": status,
    }  # fmt: skip


def _escape(text: str) -> str:
    """Message text is shown as text: Markdown control characters and HTML are escaped."""
    return re.sub(r"([\\`*_{}\[\]<>()#+!|~-])", r"\\\1", text)


def main() -> None:
    app = ui.Application(
        title="Inbox", width=1060, height=720, profile="restricted",
        app_id="neutralino_workspace_inbox",
    )  # fmt: skip
    build(app)
    app.run()


if __name__ == "__main__":
    main()
