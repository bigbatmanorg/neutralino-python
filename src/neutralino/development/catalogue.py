"""Installed discovery data for the CLI: the UI component contracts
(``_data/ui/contracts.json``), exportable examples (``_data/examples/<name>/``),
portable skills (``_data/skills/<name>/SKILL.md``) and the Explorer launch hook
(``_data/explorer/app.py``). Everything is read from the installed package;
nothing is fetched. Exports use the scaffold's no-clobber, no-link policy.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from importlib import resources as importlib_resources
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from ..errors import UnsupportedError, ValidationError
from ..types import UNSET
from .files import write_files

if TYPE_CHECKING:
    from .. import ui

__all__ = [
    "data_dir",
    "describe_component",
    "explorer_entry",
    "export_example",
    "export_skills",
    "list_components",
    "list_examples",
    "list_skills",
]

_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}")
_MAX_FILE = 32 * 1024 * 1024
_MAX_FILES = 5000


def data_dir() -> Path:
    """``neutralino/_data`` of the installed package (``NEUTRALINO_DATA_DIR``
    overrides it, for tests and for checking a staged tree)."""
    override = os.environ.get("NEUTRALINO_DATA_DIR")
    if override:
        return Path(override)
    return Path(str(importlib_resources.files("neutralino").joinpath("_data")))


# ----------------------------------------------------------------- components
def _contracts() -> list[dict[str, Any]]:
    path = data_dir() / "ui" / "contracts.json"
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError) as e:
        raise UnsupportedError(
            f"the UI component registry {path} is missing or unreadable ({e}); "
            "reinstall neutralino-python"
        ) from None
    comps = cast("dict[str, Any]", data).get("components") if isinstance(data, dict) else None
    if not isinstance(comps, list):
        raise UnsupportedError(f"the UI component registry {path} is invalid")
    return [c for c in cast("list[Any]", comps) if isinstance(c, dict)]


def list_components() -> list[dict[str, Any]]:
    """Name, family, base and description of every contract, sorted by name."""
    rows = [
        {
            "name": str(c.get("name", "")),
            "family": str(c.get("family", "")),
            "base": str(c.get("base", "")),
            "description": str(c.get("description", "")),
        }
        for c in _contracts()
    ]
    return sorted(rows, key=lambda r: r["name"].lower())


def describe_component(name: str) -> dict[str, Any]:
    comps = _contracts()
    for c in comps:
        if c.get("name") == name:
            return {**c, "keywords": _python_keywords(c)}
    lower = {str(c.get("name", "")).lower(): str(c.get("name")) for c in comps}
    hint = lower.get(name.lower())
    more = f" (did you mean {hint}?)" if hint else "; see: neutralino components list"
    raise ValidationError(f"unknown component {name!r}{more}")


def _python_keywords(c: Mapping[str, Any]) -> list[str]:
    """Keywords of the ``ui`` class that are not contract props or positional
    arguments: ``on_<event>`` handlers, ``sync``, ``validator``, ``styles`` ..."""
    import inspect

    from .. import ui

    cls = getattr(ui, str(c.get("name")), None)
    if cls is None:
        return []
    props = cast("list[dict[str, Any]]", c.get("props") or [])
    positional = cast("list[Any]", c.get("positional") or [])
    taken = {str(p.get("name")) for p in props} | {str(x) for x in positional}
    params = inspect.signature(cls.__init__).parameters.values()
    return [
        p.name
        for p in params
        if p.name != "self"
        and p.name not in taken
        and p.kind in (p.KEYWORD_ONLY, p.POSITIONAL_OR_KEYWORD)
    ]


def format_component(c: dict[str, Any]) -> str:
    """Human-readable contract (stable order, no runtime data)."""
    out = [f"{c.get('name')} ({c.get('family', '')}, base {c.get('base', '')})"]
    if c.get("description"):
        out.append(f"  {c['description']}")
    if c.get("positional"):
        out.append(f"  positional: {', '.join(map(str, c['positional']))}")
    out.append(f"  children: {'yes' if c.get('children') else 'no'}")
    props = cast("list[dict[str, Any]]", c.get("props") or [])
    if props:
        out.append("  props:")
        for p in props:
            kind = str(p.get("kind", ""))
            if p.get("values"):
                kind += " " + "|".join(map(str, p["values"]))
            extra = "" if not p.get("nullable") else " (nullable)"
            doc = f"  - {p['doc']}" if p.get("doc") else ""
            out.append(f"    {p.get('name')}: {kind}{extra}{doc}")
    events = cast("list[dict[str, Any]]", c.get("events") or [])
    if events:
        out.append("  events: " + ", ".join(str(e.get("name")) for e in events))
    if c.get("keywords"):
        out.append("  keywords: " + ", ".join(map(str, c["keywords"])))
    slots = cast("list[dict[str, Any]]", c.get("slots") or [])
    if slots:
        out.append("  slots: " + ", ".join(str(s.get("name")) for s in slots))
    examples = cast("list[dict[str, Any]]", c.get("examples") or [])
    for ex in examples:
        out.append(f"  example: {json.dumps(ex.get('props', {}), sort_keys=True)}")
    return "\n".join(out)


# --------------------------------------------------------- examples / skills
@dataclass(frozen=True)
class Entry:
    name: str
    description: str
    path: Path


def _first_line(path: Path) -> str:
    try:
        for line in path.read_text("utf-8").splitlines():
            line = line.strip().lstrip("#").strip()
            if line:
                return line[:200]
    except (OSError, UnicodeDecodeError):
        pass
    return ""


def _frontmatter(path: Path) -> dict[str, str]:
    """``name:`` / ``description:`` of a SKILL.md YAML front matter (flat keys only)."""
    found: dict[str, str] = {}
    try:
        lines = path.read_text("utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return found
    if not lines or lines[0].strip() != "---":
        return found
    for line in lines[1:]:
        if line.strip() == "---":
            break
        key, sep, value = line.partition(":")
        if sep and key.strip() in ("name", "description"):
            found[key.strip()] = value.strip().strip("\"'")[:300]
    return found


def _subdirs(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    out: list[Path] = []
    for p in sorted(root.iterdir()):
        st = p.lstat()
        if stat.S_ISDIR(st.st_mode) and not p.name.startswith((".", "_")):
            out.append(p)
    return out


def list_examples() -> list[Entry]:
    """Every ``_data/examples/<name>/`` (a README.md first line is its description)."""
    return [
        Entry(p.name, _first_line(p / "README.md"), p)
        for p in _subdirs(data_dir() / "examples")
        if _NAME_RE.fullmatch(p.name)
    ]


def list_skills() -> list[Entry]:
    """Every ``_data/skills/<name>/`` holding a SKILL.md."""
    out: list[Entry] = []
    for p in _subdirs(data_dir() / "skills"):
        if not _NAME_RE.fullmatch(p.name) or not (p / "SKILL.md").is_file():
            continue
        meta = _frontmatter(p / "SKILL.md")
        out.append(Entry(p.name, meta.get("description", ""), p))
    return out


def _collect_tree(root: Path, prefix: str = "") -> dict[str, bytes]:
    """Regular files below ``root`` (relative POSIX path -> bytes). Links,
    special files, hidden entries and ``__pycache__`` are refused or skipped:
    links and special files make the export fail (installed data never has them)."""
    files: dict[str, bytes] = {}
    problems: list[str] = []

    def walk(directory: Path, rel: str) -> None:
        for p in sorted(directory.iterdir()):
            r = f"{rel}{p.name}"
            if p.name.startswith(".") or p.name == "__pycache__" or p.suffix in (".pyc", ".pyo"):
                continue
            st = p.lstat()
            if stat.S_ISLNK(st.st_mode):
                problems.append(f"{r}: symlink")
            elif stat.S_ISDIR(st.st_mode):
                walk(p, r + "/")
            elif stat.S_ISREG(st.st_mode):
                if st.st_size > _MAX_FILE:
                    problems.append(f"{r}: larger than {_MAX_FILE} bytes")
                    continue
                files[prefix + r] = p.read_bytes()
                if len(files) > _MAX_FILES:
                    raise ValidationError(f"{root}: more than {_MAX_FILES} files")
            else:
                problems.append(f"{r}: special file")

    walk(root, "")
    if problems:
        raise ValidationError(f"refusing to export {root}: " + "; ".join(problems[:10]))
    return files


def export_example(name: str, dest: Path, *, force: bool = False) -> Any:

    found = {e.name: e for e in list_examples()}
    if name not in found:
        names = ", ".join(sorted(found)) or "none installed"
        raise ValidationError(f"unknown example {name!r} (available: {names})")
    files = _collect_tree(found[name].path)
    dest.mkdir(parents=True, exist_ok=True)
    return write_files(dest.resolve(), cast("dict[str, str | bytes]", files), force)


def export_skills(dest: Path, *, force: bool = False, names: list[str] | None = None) -> Any:

    skills = {e.name: e for e in list_skills()}
    wanted = names or sorted(skills)
    unknown = [n for n in wanted if n not in skills]
    if unknown:
        avail = ", ".join(sorted(skills)) or "none installed"
        raise ValidationError(f"unknown skill(s) {', '.join(unknown)} (available: {avail})")
    if not wanted:
        raise ValidationError("no skills are installed in this package")
    files: dict[str, bytes] = {}
    for n in wanted:
        files.update(_collect_tree(skills[n].path, prefix=f"{n}/"))
    dest.mkdir(parents=True, exist_ok=True)
    return write_files(dest.resolve(), cast("dict[str, str | bytes]", files), force)


def export_docs(dest: Path, *, force: bool = False) -> Any:
    """Copy the offline docs (``llms.txt``, guides, reference, manifests)."""

    root = data_dir() / "docs"
    if not (root / "llms.txt").is_file():
        raise UnsupportedError(f"the offline docs are not installed in this package ({root})")
    files = _collect_tree(root)
    dest.mkdir(parents=True, exist_ok=True)
    return write_files(dest.resolve(), cast("dict[str, str | bytes]", files), force)


# ---------------------------------------------- contract examples and values
def python_from_example(spec: dict[str, Any], indent: str = "", inline: bool = False) -> str:
    """Python that builds a contract example (the same tree as the preview);
    ``inline``: one expression (slot content), children passed as ``children=``."""
    args = [f"{k}={v!r}" for k, v in spec.get("props", {}).items()]
    for slot, kids in cast("dict[str, list[Any]]", spec.get("slots", {})).items():
        built = [python_from_example(k, inline=True) for k in kids]
        args.append(f"{slot}={built[0] if len(built) == 1 else '[' + ', '.join(built) + ']'}")
    kids = cast("list[dict[str, Any]]", spec.get("children", []))
    if inline and kids:
        inner = ", ".join(python_from_example(k, inline=True) for k in kids)
        args.append(f"children=[{inner}]")
    call = f"ui.{spec['type']}({', '.join(args)})"
    if not kids or inline:
        return indent + call
    body = "\n".join(python_from_example(k, indent + "    ") for k in kids)
    return f"{indent}with {call}:\n{body}"


def component_from_example(spec: dict[str, Any]) -> ui.Component:
    """A detached component from a contract example ({type, props, slots, children})."""
    from .. import ui

    cls = getattr(ui, spec["type"])
    kw: dict[str, Any] = dict(spec.get("props", {}))
    for slot, kids in cast("dict[str, list[Any]]", spec.get("slots", {})).items():
        built = [component_from_example(k) for k in kids]
        kw[slot] = built if len(built) != 1 else built[0]
    with ui.detached():
        comp = cast("ui.Component", cls(**kw))
    for k in spec.get("children", []):
        cast("Any", comp).add(component_from_example(k))
    return comp


SIZES = ["xs", "sm", "md", "lg", "xl"]
TEXT_KINDS = {"string", "color", "url", "icon"}


def coerce(prop: dict[str, Any], raw: Any) -> Any:
    """The value an editor control's ``raw`` value means for contract ``prop``;
    ``UNSET`` for an emptied number/JSON field (the component's default).
    Raises ``ValueError`` with a message for the control."""
    kind = prop["kind"]
    if kind == "boolean":
        if not isinstance(raw, bool):
            raise ValueError("expected true or false")
        return raw
    if kind == "enum":
        if raw not in prop.get("values", []):
            raise ValueError(f"{raw!r} is not one of: " + ", ".join(prop.get("values", [])))
        return raw
    if kind in ("integer", "number"):
        if raw is None or raw == "":
            return UNSET
        try:
            num = float(raw) if isinstance(raw, str) else raw
        except ValueError:
            raise ValueError("expected a number") from None
        if isinstance(num, bool) or not isinstance(num, (int, float)):
            raise ValueError("expected a number")
        if kind == "integer":
            if num != int(num):
                raise ValueError("expected a whole number")
            return int(num)
        return num
    if kind == "size" or kind in TEXT_KINDS:
        return "" if raw is None else str(raw)
    text = "" if raw is None else str(raw)
    if not text.strip():
        return UNSET
    try:
        return json.loads(text)
    except json.JSONDecodeError as err:
        raise ValueError(
            f"invalid JSON: {err.msg} (line {err.lineno}, column {err.colno})"
        ) from None


# ------------------------------------------------------------ knowledge index
@dataclass(frozen=True)
class Resource:
    """One packaged knowledge file: a skill file, an offline doc or an
    example file, named by a stable URI (``skill://<skill>/<path>``,
    ``neutralino://docs/<path>``, ``neutralino://examples/<example>/<path>``)."""

    uri: str
    kind: str  # "skill" | "doc" | "example"
    name: str  # skill or example name ("docs" for docs)
    rel: str  # path inside the skill, example or docs tree
    size: int
    sha256: str


def _resources() -> dict[str, tuple[Resource, bytes]]:
    found: dict[str, tuple[Resource, bytes]] = {}

    def add(kind: str, name: str, prefix: str, tree: dict[str, bytes]) -> None:
        for rel, data in tree.items():
            r = Resource(
                f"{prefix}{rel}", kind, name, rel, len(data), hashlib.sha256(data).hexdigest()
            )
            found[r.uri] = (r, data)

    for e in list_skills():
        add("skill", e.name, f"skill://{e.name}/", _collect_tree(e.path))
    docs = data_dir() / "docs"
    if docs.is_dir():
        add("doc", "docs", "neutralino://docs/", _collect_tree(docs))
    for e in list_examples():
        add("example", e.name, f"neutralino://examples/{e.name}/", _collect_tree(e.path))
    return dict(sorted(found.items()))


def knowledge_index() -> list[Resource]:
    """Every packaged skill, doc and example file, sorted by URI. The same
    bytes back ``skills export``, ``docs export``, ``examples export``, the
    Explorer and the MCP resources."""
    return [r for r, _ in _resources().values()]


def knowledge_manifest() -> dict[str, Any]:
    """The index as JSON-ready data, with the SDK version it belongs to."""
    from .. import __version__

    return {
        "sdk_version": __version__,
        "resources": [
            {"uri": r.uri, "kind": r.kind, "name": r.name, "size": r.size, "sha256": r.sha256}
            for r in knowledge_index()
        ],
    }


def read_resource(uri: str) -> bytes:
    """The bytes of an indexed URI; anything else (another scheme, ``..``,
    an unknown skill) is refused with ``ValidationError``."""
    hit = _resources().get(uri)
    if hit is None:
        raise ValidationError(f"no packaged resource is named {uri!r}")
    return hit[1]


# ------------------------------------------------------------------ explorer
class CatalogueService:
    """The packaged Explorer catalogue (``_data/explorer/catalogue.json`` and
    ``sources/``, generated by ``tools/generate_catalogue.py``): groups,
    entries, search, runnable examples and their copyable source. Read once,
    never modified; shared by the Explorer and the Designer."""

    def __init__(self, root: Path | None = None) -> None:
        root = root if root is not None else data_dir() / "explorer"
        data = cast("dict[str, Any]", json.loads((root / "catalogue.json").read_text("utf-8")))
        self.root = root.resolve()
        self.groups: list[dict[str, Any]] = data["groups"]
        self.entries: dict[str, dict[str, Any]] = {e["id"]: e for e in data["entries"]}
        self.components: dict[str, dict[str, Any]] = data["components"]
        self.renderers: dict[str, Any] = data["renderers"]

    def group_title(self, gid: str) -> str:
        return next((g["title"] for g in self.groups if g["id"] == gid), gid)

    def entry(self, eid: str) -> dict[str, Any]:
        hit = self.entries.get(eid)
        if hit is None:
            raise ValidationError(f"the catalogue has no entry {eid!r}")
        return hit

    def source_path(self, rel: str) -> Path:
        """``rel`` below ``sources/`` as a real file, else ``FileNotFoundError``."""
        p = (self.root / rel).resolve()
        if not p.is_relative_to(self.root / "sources") or not p.is_file():
            raise FileNotFoundError(rel)
        return p

    def source(self, rel: str) -> str:
        """The copyable text of a packaged example file."""
        return self.source_path(rel).read_text("utf-8")

    def examples(self, group: str | None = None) -> list[dict[str, Any]]:
        """Entries with a runnable example: ``{id, title, group, source, files}``."""
        return [
            {
                "id": e["id"],
                "title": e["title"],
                "group": e["group"],
                "source": e["example"]["source"],
                "files": list(e["example"]["files"]),
            }
            for e in self.entries.values()
            if e["example"] and e["example"]["runnable"] and group in (None, e["group"])
        ]

    def search(self, query: str, limit: int = 30) -> list[dict[str, Any]]:
        """Entries whose id, title, group, subcategory or API contain every word."""
        words = query.lower().split()
        if not words:
            return []
        scored: list[tuple[int, int, dict[str, Any]]] = []
        for i, e in enumerate(self.entries.values()):
            title = str(e["title"]).lower()
            hay = " ".join(
                [e["id"], title, e["group"], e["subcategory"] or "", *e["public_api"]]
            ).lower()
            if all(w in hay for w in words):
                q = " ".join(words)
                rank = 0 if q in (e["id"].lower(), title) else 1 if title.startswith(q) else 2
                scored.append((rank, i, e))
        scored.sort(key=lambda t: (t[0], t[1]))
        return [e for _, _, e in scored[:limit]]


def example_project_files(code: str, title: str = "Example") -> dict[str, str | bytes]:
    """The files of an exported example: exactly what ``neutralino init``
    plans for ``title`` (same planner, default template and features), with
    the package's ``app.py`` replaced by ``code``."""
    from . import generator
    from .appspec import ApplicationSpec

    spec = ApplicationSpec.create(title)
    files = generator.as_files(generator.plan_package(spec))
    files[f"{spec.package}/app.py"] = code
    return files


def explorer_entry() -> Path:
    """The installed Explorer app (``_data/explorer/app.py``), or an
    environment error naming what is missing."""
    root = data_dir() / "explorer"
    entry = root / "app.py"
    if not entry.is_file() or entry.is_symlink():
        raise UnsupportedError(
            f"the Explorer is not installed in this package ({root} is missing); it ships "
            "with a neutralino-python build that includes the Explorer"
        )
    return entry
