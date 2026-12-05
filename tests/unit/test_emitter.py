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


def test_selection_with_a_path_is_refused() -> None:
    doc = rich()
    sel = next(b for b in doc["bindings"] if b["id"] == "selected")
    sel["arguments"]["keys"]["path"] = ["name"]
    with pytest.raises(ValidationError, match="not supported"):
        emit_project(doc, package="demo_app")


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
    handler(run, "click")()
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
    first = threading.Thread(target=click)
    first.start()
    assert entered.wait(10)
    click()  # ignored: the first call is still running
    release.set()
    first.join(10)
    assert calls == [""] and output.get_prop("text") == "done"
    click()  # free again
    assert calls == ["", ""]


def test_async_generator_latest_wins_writes_only_the_newest_call(generated: Path) -> None:
    doc = example()
    doc["functions"][0]["execution"] = "async_generator"
    doc["bindings"][0]["concurrency"] = "latest_wins"
    e = emit_project(doc, package="demo_app")
    assert b"async for result in reports.make_report(" in e.generated["demo_app/ui/main.py"]
    assert b"AsyncIterator[str]" in e.starters["demo_app/functions/reports.py"]
    write(e, generated)
    page = importlib.import_module("demo_app.ui.main")
    reports = importlib.import_module("demo_app.functions.reports")
    with ui.detached():
        root = page.build()
    query, run, output = root.children[1], root.children[3], root.children[4]

    async def scenario() -> list[str]:
        gate = asyncio.Event()
        seen: list[str] = []

        async def stream(query: str, *, include_details: bool = False) -> Any:
            yield f"{query} 1"
            seen.append(output.get_prop("text"))
            if query == "old":
                await gate.wait()  # the newer call starts meanwhile
            yield f"{query} 2"
            seen.append(output.get_prop("text"))

        reports.make_report = stream
        click = handler(run, "click")
        query.set_prop("value", "old")
        old = asyncio.ensure_future(click())
        await asyncio.sleep(0)
        query.set_prop("value", "new")
        await click()
        gate.set()
        await old
        return seen

    seen = asyncio.run(scenario())
    # "old 2" arrived after the newer call: superseded, never written.
    assert seen == ["old 1", "new 1", "new 2", "new 2"]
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
    asyncio.run(handler(greet, "click")())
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
    handler(table, "selection_change")()
    assert seen == [([], 'Hi "there"')] and list_text.get_prop("text") == "0"

    # generator: every yielded value is written
    written: list[str] = []
    status = sroot.children[2]

    def gen(count: float) -> Iterator[str]:
        for i in range(int(count)):
            yield f"tick {i}"
            written.append(status.get_prop("text"))

    ticks.ticks = gen
    handler(sroot.children[1], "click")()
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
