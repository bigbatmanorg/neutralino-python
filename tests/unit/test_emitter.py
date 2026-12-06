"""F02-03: the native Python emitter (spec 03, "Planner and native source
emitter"): snapshots of the generated source, determinism, literal and
identifier safety, and the generated package built with the real SDK.

Snapshots live in ``tests/unit/snapshots/emitter/<case>/`` as ``<path>.snap``.
To update them after an intended change, run::

    NEUTRALINO_UPDATE_SNAPSHOTS=1 uv run pytest -q tests/unit/test_emitter.py

and review the diff. Normal runs never write them.
"""

from __future__ import annotations

import ast
import asyncio
import copy
import dataclasses
import enum
import importlib
import json
import math
import os
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from neutralino import UNSET, ui
from neutralino.development import design
from neutralino.development.bindings import CONVERSIONS
from neutralino.development.emitter import (
    Emitted,
    Names,
    check_compiles,
    emit_project,
    identifier,
    literal,
)
from neutralino.errors import ValidationError
from neutralino.ui._theme import normalize_theme  # pyright: ignore[reportPrivateUsage]

REPO = Path(__file__).resolve().parents[2]
FIXTURES = REPO / "final-cycle" / "fixtures"
SNAPSHOTS = Path(__file__).resolve().parent / "snapshots" / "emitter"
UPDATE = os.environ.get("NEUTRALINO_UPDATE_SNAPSHOTS") == "1"


def load(path: Path) -> dict[str, Any]:
    doc = json.loads(path.read_text("utf-8"))
    doc["contract_digest"] = design.contract_digest()
    assert design.errors(design.validate_design(doc)) == []
    return doc


def example() -> dict[str, Any]:
    return load(FIXTURES / "example-design.json")


def rich() -> dict[str, Any]:
    """Three pages, two windows, slots, aliases, state, theme, every
    execution kind but async generators, every source kind."""
    return load(SNAPSHOTS / "rich-design.json")


def files(e: Emitted) -> dict[str, bytes]:
    return {**e.generated, **e.starters}


def write(e: Emitted, root: Path) -> None:
    for rel, data in files(e).items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)


# ---------------------------------------------------------------- snapshots
@pytest.mark.parametrize(("case", "make"), [("example", example), ("rich", rich)])
def test_snapshot(case: str, make: Any) -> None:
    out = files(emit_project(make(), package="demo_app"))
    snap = SNAPSHOTS / case
    if UPDATE:
        for old in snap.rglob("*.snap"):
            old.unlink()
        for rel, data in out.items():
            p = snap / f"{rel}.snap"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
    expected = {
        p.relative_to(snap).as_posix().removesuffix(".snap"): p.read_bytes()
        for p in sorted(snap.rglob("*.snap"))
    }
    assert sorted(out) == sorted(expected)
    for rel, data in out.items():
        assert data == expected[rel], f"{rel} differs from its snapshot"


def test_generated_and_starter_paths() -> None:
    e = emit_project(rich(), package="demo_app")
    assert sorted(e.generated) == [
        "demo_app/ui/__init__.py",
        "demo_app/ui/_state.py",
        "demo_app/ui/home.py",
        "demo_app/ui/inspect.py",
        "demo_app/ui/settings.py",
    ]
    # textwrap is outside the package: imported, never stubbed.
    assert sorted(e.starters) == [
        "demo_app/functions/__init__.py",
        "demo_app/functions/greetings.py",
        "demo_app/functions/live/__init__.py",
        "demo_app/functions/live/ticks.py",
    ]
    home = e.generated["demo_app/ui/home.py"].decode()
    assert "import textwrap\n" in home
    for text in map(bytes.decode, files(e).values()):
        # No design file at runtime, no interpreter, no evaluation.
        for banned in ("import json", "project.json", "eval(", "exec(", "open("):
            assert banned not in text


# -------------------------------------------------------------- determinism
def var_names(e: Emitted, rel: str) -> dict[str, str]:
    """variable -> component type of every ``name = ui.Type(...)``."""
    tree = ast.parse(e.generated[rel])
    out: dict[str, str] = {}
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Attribute)
            and isinstance(node.value.func.value, ast.Name)
            and node.value.func.value.id == "ui"
        ):
            target = node.targets[0]
            assert isinstance(target, ast.Name)
            out[target.id] = node.value.func.attr
    return out


def test_same_input_same_bytes() -> None:
    a, b = emit_project(rich(), package="demo_app"), emit_project(rich(), package="demo_app")
    assert files(a) == files(b)


def test_names_are_stable_when_nodes_pages_and_lists_are_reordered() -> None:
    doc = rich()
    before = emit_project(doc, package="demo_app")
    moved = copy.deepcopy(doc)
    body = moved["pages"][0]["root"]["slots"]["main"][0]
    body["children"].reverse()
    moved["pages"].reverse()
    moved["functions"].reverse()
    after = emit_project(moved, package="demo_app")
    rel = "demo_app/ui/home.py"
    assert var_names(before, rel) == var_names(after, rel)
    assert before.generated[rel] != after.generated[rel]  # the child order did change
    for same in ("demo_app/ui/__init__.py", "demo_app/ui/settings.py", "demo_app/ui/_state.py"):
        assert before.generated[same] == after.generated[same]
    assert before.starters == after.starters


def test_case_and_alias_collisions_resolve_by_id_not_order() -> None:
    names = var_names(emit_project(rich(), package="demo_app"), "demo_app/ui/home.py")
    # "greeting" keeps its exact name; "Greeting" gets the suffix; the alias
    # "brandTitle" becomes snake_case; the keyword id "class" and the builtin
    # "list" are renamed.
    assert names["greeting"] == "Text" and names["greeting_2"] == "Text"
    assert names["brand_title"] == "Title"
    assert names["class_"] == "Badge" and names["list_2"] == "Text"
    assert names["name"] == "TextInput"  # alias of node "name-input"


# ----------------------------------------------------------------- literals
@pytest.mark.parametrize(
    "value",
    [
        "",
        "plain",
        "it's",
        'say "hi"',
        "both ' and \"",
        'two "" one \'',
        "back\\slash \\n not a newline",
        "line\nbreak\ttab\r",
        "\x00\x1f\x7f",
        "ünïcode ✓ 漢字 😀",
        chr(0x2028) + chr(0x2029),  # line and paragraph separators
        chr(0xD800),  # a lone surrogate (JSON allows it)
        '"""',
        "'''",
        "{not} %s an f-string",
        0,
        -1,
        10**30,
        2.5,
        -0.0,
        1e16,
        1e-07,
        True,
        False,
        None,
        [],
        {},
        [1, [2, [3, {"k": None}]]],
        {"a": 1, "b": [True, "x"], "": {}},
    ],
)
def test_literal_round_trips(value: Any) -> None:
    text = literal(value)
    assert ast.literal_eval(text) == value
    assert type(ast.literal_eval(text)) is type(value)
    check_compiles(f"x = {text}\n", "literal.py")


@pytest.mark.parametrize(
    "value", [math.nan, math.inf, -math.inf, (1, 2), {1, 2}, b"x", object(), {1: "x"}]
)
def test_literal_refuses_non_json(value: Any) -> None:
    with pytest.raises(ValidationError):
        literal(value)


def test_literal_refuses_deep_nesting() -> None:
    deep: Any = []
    for _ in range(100):
        deep = [deep]
    with pytest.raises(ValidationError, match="deeply"):
        literal(deep)


def test_design_text_is_never_code() -> None:
    doc = example()
    doc["pages"][0]["title"] = '"); import os; os.system("x") #\n"""'
    doc["pages"][0]["root"]["children"][0]["props"]["text"] = "\nimport os\n"
    out = emit_project(doc, package="demo_app").generated["demo_app/ui/main.py"].decode()
    tree = ast.parse(out)
    imported = {
        a.name
        for n in ast.walk(tree)
        if isinstance(n, ast.Import | ast.ImportFrom)
        for a in n.names
    }
    assert "os" not in imported
    assert 'TITLE = \'"); import os; os.system("x") #\\n"""\'' in out


# ---------------------------------------------------------------- identifiers
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("run", "run"),
        ("name-input", "name_input"),
        ("brandTitle", "brand_title"),
        ("class", "class_"),
        ("match", "match_"),
        ("None", "none"),
        ("1st", "n_1st"),
        ("--", "n"),
        ("ünï", "n"),
    ],
)
def test_identifier(text: str, expected: str) -> None:
    assert identifier(text) == expected
    assert expected.isidentifier()


def test_names_collisions_reserved_and_order() -> None:
    keys = [("a-b", "a-b"), ("a_b", "a_b"), ("A_b", "A_b"), ("list", "list"), ("ui", "ui")]
    first = Names({"ui"})
    first.allocate_all(keys)
    second = Names({"ui"})
    second.allocate_all(list(reversed(keys)))
    for k, _ in keys:
        assert first[k] == second[k]
    assert first["a_b"] == "a_b"  # the exact spelling wins over "a-b" and "A_b"
    assert {first["a-b"], first["A_b"]} == {"a_b_2", "a_b_3"}
    assert first["list"] == "list_2" and first["ui"] == "ui_2"


def test_check_compiles_reports_generator_bugs() -> None:
    with pytest.raises(AssertionError, match=r"broken\.py"):
        check_compiles("def f(:\n", "broken.py")


# ------------------------------------------------------------- refusals
def with_function(**changes: Any) -> dict[str, Any]:
    doc = example()
    doc["functions"][0].update(changes)
    return doc


@pytest.mark.parametrize(
    ("doc", "message"),
    [
        (with_function(module="demo_app"), "package itself"),
        (with_function(module="demo_app.ui.reports"), "generated demo_app.ui"),
        (with_function(module="demo_app.class.x"), "identifier"),
        (with_function(callable="lambda"), "identifier"),
    ],
)
def test_refused_function_modules(doc: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        emit_project(doc, package="demo_app")


def test_refused_package_names() -> None:
    for bad in ("demo-app", "class", "a.b", ""):
        with pytest.raises(ValidationError):
            emit_project(example(), package=bad)


def test_required_parameter_after_default_is_refused() -> None:
    doc = example()
    doc["functions"][0]["parameters"] = [
        {"name": "a", "kind": "positional_or_keyword", "type": "int", "required": False},
        {"name": "query", "kind": "positional_or_keyword", "type": "str", "required": True},
    ]
    doc["bindings"][0]["arguments"].pop("include_details")
    with pytest.raises(ValidationError, match="follows a parameter with a default"):
        emit_project(doc, package="demo_app")


def test_positional_only_gap_is_refused() -> None:
    doc = example()
    doc["functions"][0]["parameters"] = [
        {"name": "a", "kind": "positional_only", "type": "int", "required": False, "default": 1},
        {"name": "query", "kind": "positional_only", "type": "str", "required": False},
    ]
    doc["bindings"][0]["arguments"] = {"query": {"kind": "literal", "value": "x"}}
    with pytest.raises(ValidationError, match="positional-only"):
        emit_project(doc, package="demo_app")


def test_selection_with_a_path_reads_fields_of_the_selected_rows() -> None:
    doc = rich()
    sel = next(b for b in doc["bindings"] if b["id"] == "selected")
    sel["arguments"]["keys"]["path"] = ["name"]
    text = emit_project(doc, package="demo_app").generated["demo_app/ui/home.py"]
    assert b'keys = ui.CallGroup.selected(table, ("name",))' in text


@pytest.mark.parametrize("conversion", CONVERSIONS)
def test_every_conversion_of_the_schema_is_emitted(conversion: str) -> None:
    doc = f05()
    fetch = next(b for b in doc["bindings"] if b["id"] == "fetch_run")
    fetch["arguments"]["path"]["transform"] = {"convert": conversion}
    text = emit_project(doc, package="demo_app").generated["demo_app/ui/main.py"]
    assert f'convert="{conversion}"'.encode() in text


def test_starter_annotations_come_from_the_allow_list_only() -> None:
    doc = example()
    doc["functions"][0]["parameters"][0]["type"] = "__import__('os').system('x')"
    doc["functions"][0]["returns"] = "dict[str, list[int | None]]"
    text = emit_project(doc, package="demo_app").starters["demo_app/functions/reports.py"]
    assert b"def make_report(query: Any, *, include_details: bool = False)" in text
    assert b"-> dict[str, list[int | None]]:" in text
    assert b"__import__" not in text


def test_module_inside_the_package_is_imported_not_stubbed() -> None:
    doc = with_function(module="demo_app.logic.reports")
    e = emit_project(doc, package="demo_app")
    assert b"from ..logic import reports\n" in e.generated["demo_app/ui/main.py"]
    assert sorted(e.starters) == ["demo_app/functions/__init__.py"]


# ------------------------------------------------- the generated package works
@pytest.fixture
def generated(tmp_path: Path) -> Iterator[Path]:
    """The generated package importable from ``tmp_path``; removed after."""
    sys.path.insert(0, str(tmp_path))
    try:
        yield tmp_path
    finally:
        sys.path.remove(str(tmp_path))
        for name in [m for m in sys.modules if m == "demo_app" or m.startswith("demo_app.")]:
            del sys.modules[name]
        importlib.invalidate_caches()


def handler(comp: ui.Component, event: str) -> Any:
    hs = comp.handlers(event)
    assert len(hs) == 1
    return hs[0].fn


def test_example_page_builds_with_the_sdk_and_calls_the_function(generated: Path) -> None:
    write(emit_project(example(), package="demo_app"), generated)
    page = importlib.import_module("demo_app.ui.main")
    reports = importlib.import_module("demo_app.functions.reports")
    with ui.detached():
        root = page.build()
    assert isinstance(root, ui.Stack) and root.parent is None
    assert root.get_prop("gap") == "md"
    kids = root.children
    assert [type(k).__name__ for k in kids] == ["Title", "TextInput", "Checkbox", "Button", "Text"]
    heading, query, recursive, run, output = kids
    assert heading.get_prop("text") == "Directory report" and heading.get_prop("order") == 2
    assert query.get_prop("value") == "" and recursive.get_prop("checked") is False
    assert page.ROUTE == "/" and page.TITLE == "Directory report"

    # The stub is a real stub; the binding calls the user function.
    with pytest.raises(NotImplementedError):
        reports.make_report("x")
    calls: list[tuple[str, bool]] = []

    def fake(query: str, *, include_details: bool = False) -> str:
        calls.append((query, include_details))
        return f"report for {query!r}"

    reports.make_report = fake
    query.set_prop("value", "*.txt")
    recursive.set_prop("checked", True)
    handler(run, "click")(None)
    assert calls == [("*.txt", True)]
    assert output.get_prop("text") == "report for '*.txt'"


def test_single_flight_ignores_a_call_while_one_runs(generated: Path) -> None:
    write(emit_project(example(), package="demo_app"), generated)
    page = importlib.import_module("demo_app.ui.main")
    reports = importlib.import_module("demo_app.functions.reports")
    with ui.detached():
        root = page.build()
    run, output = root.children[3], root.children[4]
    entered, release = threading.Event(), threading.Event()
    calls: list[str] = []

    def slow(query: str, *, include_details: bool = False) -> str:
        calls.append(query)
        entered.set()
        assert release.wait(10)
        return "done"

    reports.make_report = slow
    click = handler(run, "click")
    first = threading.Thread(target=click, args=(None,))
    first.start()
    assert entered.wait(10)
    click(None)  # ignored: the first call is still running
    release.set()
    first.join(10)
    assert calls == [""] and output.get_prop("text") == "done"
    click(None)  # free again
    assert calls == ["", ""]


async def settle() -> None:
    """Wait for every other task (the binding calls) to end."""
    others = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
    await asyncio.wait_for(asyncio.gather(*others, return_exceptions=True), 10)


def test_async_generator_latest_wins_cancels_the_superseded_call(generated: Path) -> None:
    doc = example()
    doc["functions"][0]["execution"] = "async_generator"
    doc["bindings"][0]["concurrency"] = "latest_wins"
    e = emit_project(doc, package="demo_app")
    text = e.generated["demo_app/ui/main.py"]
    assert b"async for item in items:" in text and b"await items.aclose()" in text
    assert b"AsyncIterator[str]" in e.starters["demo_app/functions/reports.py"]
    write(e, generated)
    page = importlib.import_module("demo_app.ui.main")
    reports = importlib.import_module("demo_app.functions.reports")
    with ui.detached():
        root = page.build()
    query, run, output = root.children[1], root.children[3], root.children[4]

    async def scenario() -> tuple[list[str], list[str]]:
        gate = asyncio.Event()
        seen: list[str] = []
        closed: list[str] = []

        async def stream(query: str, *, include_details: bool = False) -> Any:
            try:
                yield f"{query} 1"
                seen.append(output.get_prop("text"))
                if query == "old":
                    await gate.wait()  # the newer call starts meanwhile
                yield f"{query} 2"
                seen.append(output.get_prop("text"))
            finally:
                closed.append(query)

        reports.make_report = stream
        click = handler(run, "click")
        query.set_prop("value", "old")
        click(None)
        for _ in range(5):
            await asyncio.sleep(0)
        query.set_prop("value", "new")
        click(None)  # cancels the old call: its task, its generator
        gate.set()
        await settle()
        return seen, closed

    seen, closed = asyncio.run(scenario())
    # "old 2" never happened: the old task was cancelled while it waited.
    assert seen == ["old 1", "new 1", "new 2"]
    assert sorted(closed) == ["new", "old"]  # both generators were closed
    assert output.get_prop("text") == "new 2"


def test_a_terminal_in_a_design_starts_no_process(generated: Path) -> None:
    """F02A: a design can place a Terminal, but the generated code never starts a
    shell or imports the process API; attaching a session is user code."""
    doc = example()
    doc["pages"][0]["root"]["children"].append(
        {"id": "console", "type": "Terminal", "props": {"height": 240, "read_only": True}}
    )
    assert design.errors(design.validate_design(doc)) == []
    emitted = emit_project(doc, package="demo_app")
    banned = {"subprocess", "pty", "winpty", "os", "neutralino.process", "process"}
    for rel, data in files(emitted).items():
        if not rel.endswith(".py"):
            continue
        text = data.decode()
        tree = ast.parse(text)
        modules = {
            name
            for n in ast.walk(tree)
            for name in (
                [a.name for a in n.names]
                if isinstance(n, ast.Import)
                else [n.module or "", *(a.name for a in n.names)]
                if isinstance(n, ast.ImportFrom)
                else []
            )
        }
        assert not modules & banned, f"{rel} imports {sorted(modules & banned)}"
        for word in ("TerminalSession", "ProcessSession", "attach_session", "Popen"):
            assert word not in text, f"{rel} mentions {word}"
    write(emitted, generated)
    page = importlib.import_module("demo_app.ui.main")
    with ui.detached():
        root = page.build()
    console = root.children[-1]
    assert isinstance(console, ui.Terminal)
    assert console.get_prop("height") == 240 and console.get_prop("read_only") is True
    assert console.status == "detached"


def test_streaming_components_in_a_design_open_no_connection(generated: Path) -> None:
    """F02C: a design can place StreamingText, StreamingMarkdown and LogViewer; the
    generated code imports no HTTP or process module (feeding them is user code)."""
    doc = example()
    doc["pages"][0]["root"]["children"] += [
        {"id": "answer", "type": "StreamingMarkdown", "props": {"height": 200}},
        {"id": "raw", "type": "StreamingText", "props": {"monospace": True}},
        {"id": "events", "type": "LogViewer", "props": {"max_records": 1000}},
    ]
    assert design.errors(design.validate_design(doc)) == []
    emitted = emit_project(doc, package="demo_app")
    banned = ("httpx2", "neutralino.streaming", "neutralino.process", "subprocess", "urllib")
    for rel, data in files(emitted).items():
        if rel.endswith(".py"):
            text = data.decode()
            assert not [b for b in banned if b in text], rel
    write(emitted, generated)
    page = importlib.import_module("demo_app.ui.main")
    with ui.detached():
        root = page.build()
    answer, raw, events = root.children[-3:]
    assert isinstance(answer, ui.StreamingMarkdown) and answer.status == "streaming"
    assert isinstance(raw, ui.StreamingText) and raw.get_prop("monospace") is True
    assert isinstance(events, ui.LogViewer) and events.total == 0


def test_rich_pages_build_with_slots_state_events_and_windows(generated: Path) -> None:
    write(emit_project(rich(), package="demo_app"), generated)
    home = importlib.import_module("demo_app.ui.home")
    settings = importlib.import_module("demo_app.ui.settings")
    package = importlib.import_module("demo_app.ui")
    functions = importlib.import_module("demo_app.functions")
    greetings = importlib.import_module("demo_app.functions.greetings")
    ticks = importlib.import_module("demo_app.functions.live.ticks")
    with ui.detached():
        shell = home.build()
        sroot = settings.build()
    assert isinstance(shell, ui.AppShell)
    (top,) = shell.slot("header")
    (body,) = shell.slot("main")
    assert isinstance(top, ui.Group) and isinstance(top.children[0], ui.Title)
    name, greet, greeting, greeting2, list_text, table = body.children
    (hint,) = name.slot("right_section")
    (icon,) = greet.slot("left_section")
    assert isinstance(hint, ui.Badge) and isinstance(icon, ui.Badge)
    assert greeting.get_prop("text") == "Line 1\nTab\t\"quoted\" \\ back — ünïcode ✓ 'single'"
    assert isinstance(greeting2, ui.Text) and isinstance(table, ui.DataTable)
    assert table.get_prop("total") is None  # null kept, distinct from absent
    assert sroot.get_prop("gap") is UNSET  # absent in the design: not passed at all

    # async + latest_wins
    async def greet_fn(name: str, /, *, excited: bool = False) -> str:
        return f"Hello {name}{'!' if excited else ''}"

    greetings.greet = greet_fn
    name.set_prop("value", "Ada")

    async def click_greet() -> None:
        handler(greet, "click")(None)
        await settle()

    asyncio.run(click_greet())
    assert greeting.get_prop("text") == "Hello Ada!"

    # event source + a stdlib function
    handler(name, "change")(SimpleNamespace(value="a b c d e f g h i j k l m n o p"))
    assert hint.get_prop("text") == "a b c d e f g [...]"

    # selection + state sources
    seen: list[tuple[Any, Any]] = []

    def count_selected(keys: list[Any], label: Any = None, **options: object) -> str:
        seen.append((keys, label))
        return str(len(keys))

    functions.count_selected = count_selected
    handler(table, "selection_change")(None)
    assert seen == [([], 'Hi "there"')] and list_text.get_prop("text") == "0"

    # generator: every yielded value is written
    written: list[str] = []
    status = sroot.children[2]

    def gen(count: float) -> Iterator[str]:
        for i in range(int(count)):
            yield f"tick {i}"
            written.append(status.get_prop("text"))

    ticks.ticks = gen
    handler(sroot.children[1], "click")(None)
    assert written == ["tick 0", "tick 1", "tick 2"]

    # ui/__init__: the registration and the application settings
    class FakeApp:
        def __init__(self) -> None:
            self.pages: dict[str, Any] = {}
            self.windows: list[tuple[str, dict[str, Any]]] = []

        def page(self, route: str) -> Any:
            def register(fn: Any) -> Any:
                self.pages[route] = fn
                return fn

            return register

        def window(self, route: str, **kw: Any) -> None:
            self.windows.append((route, kw))

    app = FakeApp()
    package.register(app)
    inspect_page = importlib.import_module("demo_app.ui.inspect")
    assert app.pages == {
        "/": home.build,
        "/settings": settings.build,
        "/inspect": inspect_page.build,
    }
    assert app.windows == [("/inspect", {"title": "Inspector", "width": 480})]
    assert package.SETTINGS["title"] == "Workbench"
    normalize_theme(package.SETTINGS["theme"])  # the SDK accepts the generated theme
    state = importlib.import_module("demo_app.ui._state")
    assert state.items.value == [1, 2.5, None]


def test_generated_code_passes_ruff(tmp_path: Path) -> None:
    write(emit_project(rich(), package="demo_app"), tmp_path)
    write(emit_project(example(), package="demo_app"), tmp_path / "example")
    write(emit_project(f05(), package="demo_app"), tmp_path / "f05")
    common = ["--isolated", "--line-length", "100"]
    rules = ["--target-version", "py311", "--select", "E,F,W,I,UP,B,SIM,RUF,ASYNC,S,PTH"]
    check = subprocess.run(
        [sys.executable, "-m", "ruff", "check", *common, *rules, "."],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert check.returncode == 0, check.stdout + check.stderr
    fmt = subprocess.run(
        [sys.executable, "-m", "ruff", "format", *common, "--check", "."],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert fmt.returncode == 0, fmt.stdout + fmt.stderr


# ------------------------------------------------- F05: functional bindings
def comp(cid: str, ctype: str, **props: Any) -> dict[str, Any]:
    return {"id": cid, "type": ctype, "props": props}


def param(
    name: str, ptype: str, *, kind: str = "positional_or_keyword", **more: Any
) -> dict[str, Any]:
    out = {"name": name, "kind": kind, "type": ptype, "required": "default" not in more}
    out.update(more)
    return out


def f05() -> dict[str, Any]:
    """Every F05 binding feature on one page (functions in demo_app.functions.work)."""
    doc = design.new_design(title="F05")
    doc["pages"][0]["root"]["children"] = [
        comp("path", "TextInput", label="Path", value="/data"),
        comp("count", "TextInput", label="Count", value="2"),
        comp("color", "Select", label="Color", data=["red", "green"], value="red"),
        comp("run", "Button", label="Run"),
        comp("stop", "Button", label="Stop"),
        comp("scanbtn", "Button", label="Scan"),
        comp("fetchbtn", "Button", label="Fetch"),
        comp("pick", "Button", label="Pick"),
        comp("bar", "Progress", value=0),
        comp("err", "Text", text=""),
        comp("log", "LogViewer", height=200),
        comp("json", "JsonViewer"),
        comp("out", "Text", text=""),
        comp(
            "table",
            "DataTable",
            columns=[{"key": "name", "title": "Name"}],
            rows=[{"id": 1, "name": "a"}, {"id": 2, "name": "b"}],
            selection="multiple",
        ),
    ]
    doc["pages"].append(
        {"id": "done", "route": "/done", "title": "Done", "root": comp("donebox", "Stack")}
    )
    doc["state"] = {"last": None}
    mod = "demo_app.functions.work"
    color = param(
        "color",
        "Color | None",
        kind="keyword_only",
        default=None,
        structure="enum",
        constraints={"options": ["red", "green"]},
    )
    ctx = param("ctx", "Any", kind="keyword_only", default=None)
    doc["functions"] = [
        {
            "id": "process",
            "module": mod,
            "callable": "process",
            "execution": "sync",
            "parameters": [param("path", "str"), param("count", "int", default=1), color, ctx],
            "returns": "list[dict[str, Any]]",
        },
        {
            "id": "scan",
            "module": mod,
            "callable": "scan",
            "execution": "generator",
            "parameters": [param("path", "str"), ctx],
            "returns": "Iterator[Any]",
        },
        {
            "id": "fetch",
            "module": mod,
            "callable": "fetch",
            "execution": "async",
            "parameters": [param("path", "str")],
            "returns": "str",
        },
        {
            "id": "load",
            "module": mod,
            "callable": "load",
            "execution": "sync",
            "parameters": [param("limit", "int | None", default=5)],
            "returns": "dict[str, Any]",
        },
        {
            "id": "pick",
            "module": mod,
            "callable": "pick",
            "execution": "sync",
            "parameters": [
                param("names", "list[str]"),
                param(
                    "options",
                    "Options",
                    structure="dataclass",
                    fields=[
                        {"name": "root", "type": "str", "required": True},
                        {"name": "depth", "type": "int", "required": False, "default": 1},
                    ],
                ),
            ],
            "returns": "str",
        },
    ]
    count = {
        "kind": "component",
        "node": "count",
        "property": "value",
        "transform": {"convert": "int"},
    }
    doc["bindings"] = [
        {
            "id": "process_run",
            "page": "main",
            "trigger": {"node": "run", "event": "click"},
            "function": "process",
            "arguments": {
                "path": {"kind": "component", "node": "path", "property": "value"},
                "count": count,
                "color": {"kind": "component", "node": "color", "property": "value"},
            },
            "result": {"node": "table", "property": "rows"},
            "outputs": [
                {"kind": "state", "key": "last", "path": [0, "name"]},
                {"kind": "notify", "level": "success"},
                {"kind": "navigate", "route": "/done"},
            ],
            "loading": {"node": "run"},
            "error": {"kind": "component", "node": "err", "property": "text"},
            "cancel": {"node": "stop", "event": "click"},
            "concurrency": "latest_wins",
        },
        {
            "id": "scan_run",
            "page": "main",
            "trigger": {"node": "scanbtn", "event": "click"},
            "function": "scan",
            "arguments": {"path": {"kind": "component", "node": "path", "property": "value"}},
            "outputs": [{"kind": "component", "node": "log", "property": "log"}],
            "progress": {"node": "bar", "property": "value"},
            "loading": {"node": "scanbtn"},
            "error": {"kind": "notify"},
            "cancel": {"node": "stop", "event": "click"},
        },
        {
            "id": "fetch_run",
            "page": "main",
            "trigger": {"node": "fetchbtn", "event": "click"},
            "function": "fetch",
            "arguments": {"path": {"kind": "component", "node": "path", "property": "value"}},
            "result": {"node": "out", "property": "text"},
            "concurrency": "latest_wins",
        },
        {
            "id": "load_build",
            "page": "main",
            "trigger": {"lifecycle": "page_build"},
            "function": "load",
            "arguments": {"limit": {"kind": "literal", "value": None}},
            "outputs": [{"kind": "component", "node": "json", "property": "value"}],
        },
        {
            "id": "pick_run",
            "page": "main",
            "trigger": {"node": "pick", "event": "click"},
            "function": "pick",
            "arguments": {
                "names": {"kind": "selection", "node": "table", "path": ["name"]},
                "options": {
                    "kind": "fields",
                    "fields": {
                        "root": {"kind": "component", "node": "path", "property": "value"},
                        "depth": count,
                    },
                },
            },
            "result": {"node": "out", "property": "text"},
            "concurrency": "parallel",
        },
    ]
    assert design.errors(design.validate_design(doc)) == []
    return doc


class FakeWindow:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any, dict[str, Any]]] = []

    def notify(self, message: Any, **kw: Any) -> None:
        self.calls.append(("notify", message, kw))

    def navigate(self, route: str) -> None:
        self.calls.append(("navigate", route, {}))


class Color(enum.Enum):
    RED = "red"
    GREEN = "green"


@dataclasses.dataclass
class Options:
    root: str
    depth: int = 1


@dataclasses.dataclass
class Row:
    id: int
    name: str


@pytest.fixture
def f05_page(generated: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    """The F05 page built detached, the function module with the test's
    classes, the generated state, and a fake current window."""
    write(emit_project(f05(), package="demo_app"), generated)
    work = importlib.import_module("demo_app.functions.work")
    work.Color = Color
    work.Options = Options
    work.load = lambda limit=5: {"limit": limit}
    window = FakeWindow()
    monkeypatch.setattr(ui, "current_window", lambda: window)
    page = importlib.import_module("demo_app.ui.main")
    state = importlib.import_module("demo_app.ui._state")
    with ui.detached():
        root = page.build()
    nodes = {c.id: c for c in root.children}
    ns = SimpleNamespace(work=work, window=window, state=state, root=root)
    names = [
        "path",
        "count",
        "color",
        "run",
        "stop",
        "scanbtn",
        "fetchbtn",
        "pick",
        "bar",
        "err",
        "log",
        "json",
        "out",
        "table",
    ]
    for name, c in zip(names, root.children, strict=True):
        setattr(ns, name, c)
    assert len(nodes) == len(names)
    yield ns


def test_page_build_runs_once_with_a_null_literal(f05_page: SimpleNamespace) -> None:
    # load(limit=None): the null literal is passed as None, not omitted
    assert f05_page.json.get_prop("value") == {"limit": None}


def test_outputs_transforms_enum_and_ctx(f05_page: SimpleNamespace) -> None:
    p = f05_page
    seen: list[tuple[Any, ...]] = []

    def process(
        path: str, count: int = 1, *, color: Color | None = None, ctx: Any = None
    ) -> list[Row]:
        seen.append((path, count, color, type(ctx).__name__, p.run.get_prop("loading")))
        return [Row(1, "x"), Row(2, "y")]

    p.work.process = process
    handler(p.run, "click")(None)
    assert seen == [("/data", 2, Color.RED, "CallContext", True)]
    assert p.table.get_prop("rows") == [{"id": 1, "name": "x"}, {"id": 2, "name": "y"}]
    assert p.state.last.value == "x"  # path [0, "name"] of the dataclass row
    assert p.window.calls == [
        ("notify", '[{"id": 1, "name": "x"}, {"id": 2, "name": "y"}]', {"color": "green"}),
        ("navigate", "/done", {}),
    ]
    assert p.run.get_prop("loading") is False


def test_error_output_and_loading_reset_after_an_exception(f05_page: SimpleNamespace) -> None:
    p = f05_page
    before = p.table.get_prop("rows")

    def process(path: str, count: int = 1, **kw: Any) -> Any:
        raise ValueError(f"cannot read {path}")

    p.work.process = process
    handler(p.run, "click")(None)
    assert p.err.get_prop("text") == "cannot read /data"
    assert p.run.get_prop("loading") is False
    assert p.table.get_prop("rows") == before and p.window.calls == []
    # a required input left unset never reaches the function
    p.path.set_prop("value", UNSET)
    handler(p.run, "click")(None)
    assert p.err.get_prop("text") == "path is required"
    # a failed conversion is an error, not a wrong value
    p.path.set_prop("value", "/data")
    p.count.set_prop("value", "two")
    handler(p.run, "click")(None)
    assert "invalid literal for int()" in p.err.get_prop("text")


def test_selection_path_and_dataclass_fields(f05_page: SimpleNamespace) -> None:
    p = f05_page
    got: list[Any] = []

    def pick(names: list[str], options: Options) -> str:
        got.append((names, options))
        return f"{len(names)} picked"

    p.work.pick = pick
    p.table.set_prop("selected", [2])
    handler(p.pick, "click")(None)
    assert got == [(["b"], Options(root="/data", depth=2))]
    assert p.out.get_prop("text") == "1 picked"


def test_superseded_sync_result_is_never_written(f05_page: SimpleNamespace) -> None:
    p = f05_page
    entered, release = threading.Event(), threading.Event()
    contexts: list[Any] = []

    def process(path: str, count: int = 1, *, color: Any = None, ctx: Any = None) -> list[Row]:
        contexts.append(ctx)
        if path == "/old":
            entered.set()
            assert release.wait(10)
            return [Row(9, "old")]
        return [Row(1, "new")]

    p.work.process = process
    click = handler(p.run, "click")
    p.path.set_prop("value", "/old")
    first = threading.Thread(target=click, args=(None,))
    first.start()
    assert entered.wait(10)
    p.path.set_prop("value", "/new")
    click(None)  # latest_wins: supersedes the running call
    assert contexts[0].cancelled and not contexts[1].cancelled
    release.set()
    first.join(10)
    assert not first.is_alive()
    assert p.table.get_prop("rows") == [{"id": 1, "name": "new"}]
    assert p.state.last.value == "new"
    assert [c[0] for c in p.window.calls] == ["notify", "navigate"]  # once, for the new call
    assert p.run.get_prop("loading") is False


def test_cancel_mid_stream_closes_the_generator(f05_page: SimpleNamespace) -> None:
    p = f05_page
    second, release = threading.Event(), threading.Event()
    closed: list[bool] = []

    def scan(path: str, *, ctx: Any = None) -> Iterator[Any]:
        try:
            yield "first line"
            yield (1, 4)
            second.set()
            assert release.wait(10)
            yield "after cancel"
            yield (4, 4)
        finally:
            closed.append(True)

    p.work.scan = scan
    t = threading.Thread(target=handler(p.scanbtn, "click"), args=(None,))
    t.start()
    assert second.wait(10)
    assert p.scanbtn.get_prop("loading") is True
    assert p.bar.get_prop("value") == 25.0
    for h in p.stop.handlers("click"):  # Stop cancels both bindings
        h.fn(None)
    # cancel: loading resets at once, while the sync work is still blocked
    assert p.scanbtn.get_prop("loading") is False
    release.set()
    t.join(10)
    assert not t.is_alive() and closed == [True]
    assert [r["message"] for r in p.log.records()] == ["first line"]
    assert p.bar.get_prop("value") == 25.0  # (4, 4) never written


def test_generator_error_notifies_and_single_flight_ignores(f05_page: SimpleNamespace) -> None:
    p = f05_page
    entered, release = threading.Event(), threading.Event()
    runs: list[str] = []

    def scan(path: str, *, ctx: Any = None) -> Iterator[Any]:
        runs.append(path)
        entered.set()
        assert release.wait(10)
        yield "x"
        raise OSError("disk gone")

    p.work.scan = scan
    click = handler(p.scanbtn, "click")
    t = threading.Thread(target=click, args=(None,))
    t.start()
    assert entered.wait(10)
    click(None)  # single_flight (default): ignored while the first runs
    release.set()
    t.join(10)
    assert runs == ["/data"]
    assert p.window.calls == [("notify", "disk gone", {"title": "Error", "color": "red"})]
    assert p.scanbtn.get_prop("loading") is False


def test_latest_wins_cancels_superseded_async_work(f05_page: SimpleNamespace) -> None:
    p = f05_page
    events: list[str] = []

    async def scenario() -> None:
        started = asyncio.Event()

        async def fetch(path: str) -> str:
            events.append(f"start {path}")
            if path == "/slow":
                started.set()
                try:
                    await asyncio.sleep(30)
                except asyncio.CancelledError:
                    events.append("cancelled /slow")
                    raise
            return f"fetched {path}"

        p.work.fetch = fetch
        click = handler(p.fetchbtn, "click")
        p.path.set_prop("value", "/slow")
        click(None)
        await asyncio.wait_for(started.wait(), 10)
        p.path.set_prop("value", "/fast")
        click(None)
        await settle()

    asyncio.run(scenario())
    # the new call cancels the old task before it starts
    assert events == ["start /slow", "cancelled /slow", "start /fast"]
    assert p.out.get_prop("text") == "fetched /fast"


def test_call_group_policies_and_values() -> None:
    group = ui.CallGroup("parallel")
    a = group.start(lambda ctx: None)
    assert a is not None and group.running == 1  # nothing finished it
    assert group.finish(a) is True and group.finish(a) is False
    with pytest.raises(ValidationError):
        ui.CallGroup("queue")  # type: ignore[arg-type]
    v = ui.CallGroup.value
    assert v(UNSET) is None
    assert v({"a": [1, {"b": "2"}]}, path=("a", 1, "b"), convert="int") == 2
    assert v(SimpleNamespace(value="yes"), path=("value",), convert="bool") is True
    assert v("2024-02-03", convert="date").isoformat() == "2024-02-03"
    assert v(None, path=("a",)) is None
    assert v("/tmp/x", convert="path") == Path("/tmp/x")
    assert v("", convert="path") is None  # an empty field is unset, never "."
    assert v('{"a": [1, 2]}', convert="json") == {"a": [1, 2]}
    assert v("  ", convert="json") is None and v([1], convert="json") == [1]
    with pytest.raises(ValueError, match="not JSON"):
        v("{bad", convert="json")
    assert ui.CallGroup.progress((1, 4)) == 25.0
    assert ui.CallGroup.progress((5, 0)) == 0.0
    assert ui.CallGroup.progress(("a", 1)) is None and ui.CallGroup.progress("x") is None
    to_prop = ui.CallGroup.to_prop
    assert to_prop(None, "string") == "" and to_prop(b"abc", "string") == "3 bytes"
    assert to_prop(Path("/x"), "string") == "/x" and to_prop(3, "string") == "3"
    assert to_prop([1, "a"], "records") == [{"value": 1}, {"value": "a"}]
    assert to_prop({"p": Path("/x"), "c": Color.RED}, "json") == {"p": "/x", "c": "red"}
    with pytest.raises(ValidationError, match="never repr"):
        to_prop(object(), "json")


def test_call_group_async_without_a_loop_is_refused() -> None:
    async def work(ctx: Any) -> None:
        pass

    group = ui.CallGroup("single_flight")
    with pytest.raises(ValidationError, match="running window or event loop"):
        group.start(work)
    assert group.running == 0  # the refused call does not block the next one
