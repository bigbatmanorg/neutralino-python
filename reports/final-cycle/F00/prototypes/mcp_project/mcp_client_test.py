"""F00-06 MCP probe: drive mcp_server.py with the SDK's own client over a real subprocess.

Run: ``python -I mcp_client_test.py [--tmp DIR] [--trace-dir DIR]`` (Linux or Windows).
Each server runs behind stdio_tee.py so the exact server stdout and a two-way
trace are kept. Prints one JSON summary; exit 1 if any check failed.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Literal

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import mcp  # noqa: E402
import mcp_types as types  # noqa: E402
import service  # noqa: E402
from mcp import Client  # noqa: E402
from mcp.client.extension import advertise  # noqa: E402
from mcp.client.stdio import StdioServerParameters  # noqa: E402
from pydantic import TypeAdapter  # noqa: E402

REPO = HERE.parents[4]
DESIGN = json.loads((REPO / "final-cycle/fixtures/example-design.json").read_text("utf-8"))
SKILLS_EXT = "io.modelcontextprotocol/skills"
READ_TOOLS = {"list_skills", "get_skill", "inspect_project", "validate", "read_project_source"}


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


class SkillsList(types.Request[dict[str, Any] | None, Literal["skills/list"]]):
    method: Literal["skills/list"] = "skills/list"
    params: dict[str, Any] | None = None


class SkillsGet(types.Request[dict[str, Any], Literal["skills/get"]]):
    method: Literal["skills/get"] = "skills/get"
    params: dict[str, Any]


ANY = TypeAdapter(dict[str, Any])


class Probe:
    def __init__(self, tmp: Path, trace_dir: Path) -> None:
        self.tmp = tmp
        self.trace_dir = trace_dir
        self.counts: dict[str, dict[str, int]] = {}
        self.failures: list[str] = []
        self.facts: dict[str, Any] = {}
        self.ws = tmp / "workspace"
        self.ws.mkdir()
        (tmp / "outside").mkdir()
        (tmp / "outside" / "secret.txt").write_text("secret", "utf-8")
        self.links: dict[str, bool] = {}
        self.export = tmp / "export"
        cli = "import sys; from neutralino.cli import main; sys.exit(main(sys.argv[1:]))"
        subprocess.run(
            [sys.executable, "-I", "-c", cli, "skills", "export", str(self.export)],
            check=True,
            capture_output=True,
        )

    def link(self, name: str, link: Path, target: Path, directory: bool) -> None:
        """Symlink; on Windows fall back to a junction for directories (no privilege needed)."""
        try:
            link.symlink_to(target, target_is_directory=directory)
            self.links[name] = True
            return
        except OSError:
            if sys.platform != "win32":
                raise
        ok = False
        if directory:
            r = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True
            )
            ok = r.returncode == 0
        self.links[name] = ok

    def check(self, sc: str, cond: bool, what: str) -> bool:
        d = self.counts.setdefault(sc, {"pass": 0, "fail": 0})
        d["pass" if cond else "fail"] += 1
        if not cond:
            self.failures.append(f"{sc}: {what}")
        return cond

    def new_project(self, name: str) -> None:
        r = service.create_project(self.ws, name, DESIGN, allow_write=True)
        assert r["ok"], r

    def params(self, tag: str, *flags: str) -> tuple[StdioServerParameters, dict[str, Path]]:
        files = {k: self.trace_dir / f"mcp-{tag}-{k}.log" for k in ("stdout", "trace", "stderr")}
        args = [
            "-I",
            str(HERE / "stdio_tee.py"),
            str(files["stdout"]),
            str(files["trace"]),
            str(files["stderr"]),
            "--",
            sys.executable,
            "-I",
            str(HERE / "mcp_server.py"),
            "--workspace",
            str(self.ws),
            *flags,
        ]
        return StdioServerParameters(command=sys.executable, args=args), files

    def check_stdout(self, sc: str, files: dict[str, Path], noise: bool) -> None:
        lines = files["stdout"].read_bytes().splitlines()
        bad = 0
        for line in lines:
            try:
                msg = json.loads(line)
                bad += not (isinstance(msg, dict) and msg.get("jsonrpc") == "2.0")
            except ValueError:
                bad += 1
        self.check(
            sc, bool(lines) and bad == 0, f"{bad} of {len(lines)} stdout lines are not JSON-RPC"
        )
        self.counts[sc]["stdout_lines"] = len(lines)
        self.counts[sc]["stdout_non_jsonrpc"] = bad
        if noise:
            err = files["stderr"].read_text("utf-8", "replace")
            out = files["stdout"].read_text("utf-8", "replace")
            for m in ("NOISE-LOGGING", "NOISE-PRINT", "NOISE-CHILD"):
                self.check(sc, m in err and m not in out, f"{m} not on stderr only")


def tool_result(r: types.CallToolResult) -> dict[str, Any]:
    data = r.structured_content
    assert isinstance(data, dict), r
    assert bool(r.is_error) == (not data["ok"]), r
    return data


def code(r: dict[str, Any]) -> str | None:
    return None if r["ok"] else r["error"]["code"]


async def all_resources(c: Client) -> list[types.Resource]:
    out: list[types.Resource] = []
    cursor = None
    while True:
        page = await c.list_resources(cursor=cursor)
        out.extend(page.resources)
        cursor = page.next_cursor
        if not cursor:
            return out


async def readonly_session(p: Probe, mode: str) -> None:
    sc = f"readonly/{mode}"
    params, files = p.params(f"readonly-{mode}", "--noise-probe")
    async with Client(params, mode=mode, read_timeout_seconds=60) as c:
        p.facts[f"{mode}_protocol_version"] = c.protocol_version
        p.facts[f"{mode}_server_info"] = (
            c.server_info.model_dump(mode="json") if c.server_info else None
        )
        caps = c.server_capabilities.model_dump(mode="json", by_alias=True, exclude_none=True)
        p.facts[f"{mode}_server_capabilities"] = caps
        p.check(sc, "skill://neutralino-python/SKILL.md" in (c.instructions or ""), "instructions")
        tools = {t.name: t for t in (await c.list_tools()).tools}
        p.check(
            sc,
            set(tools) == READ_TOOLS | {"apply_commands", "noise_probe"},
            f"tools {sorted(tools)}",
        )
        for name in READ_TOOLS:
            p.check(
                sc,
                bool(tools[name].annotations and tools[name].annotations.read_only_hint),
                f"{name} not readOnly",
            )
        p.check(
            sc,
            tools["apply_commands"].annotations.read_only_hint is False,
            "apply_commands annotation",
        )  # type: ignore[union-attr]

        # Resources: exact bytes and SHA-256 against skills/ and `neutralino skills export`.
        res = [r for r in await all_resources(c) if str(r.uri).startswith("skill://")]
        canonical = {
            f"{d.name}/{f.relative_to(d).as_posix()}": f.read_bytes()
            for d in sorted((REPO / "skills").iterdir())
            if d.is_dir()
            for f in sorted(d.rglob("*"))
            if f.is_file()
        }
        p.check(
            sc,
            len(res) == len(canonical),
            f"{len(res)} resources vs {len(canonical)} canonical files",
        )
        matched = 0
        for r in res:
            rel = str(r.uri)[len("skill://") :]
            got = await c.read_resource(str(r.uri))
            body = got.contents[0]
            data = body.text.encode("utf-8") if hasattr(body, "text") else b""
            exported = (p.export / rel).read_bytes()
            meta = (r.meta or {}).get("neutralino/sha256")
            same = sha(data) == sha(canonical.get(rel, b"-")) == sha(exported) == meta
            matched += same
            p.check(sc, same, f"hash parity {rel}")
        p.counts[sc]["skill_files_hash_equal"] = matched
        templates = (await c.list_resource_templates()).resource_templates
        p.check(
            sc,
            any(t.uri_template == "neutralino://skills/{name}/manifest" for t in templates),
            "template listed",
        )
        m = await c.read_resource("neutralino://skills/neutralino-ui/manifest")
        man = json.loads(m.contents[0].text)  # type: ignore[union-attr]
        p.check(sc, man["frontmatter"]["name"] == "neutralino-ui", "template read")

        # Fallback tools.
        ls = tool_result(await c.call_tool("list_skills", {}))
        p.check(sc, len(ls["skills"]) == 9, f"{len(ls['skills'])} skills")
        gs = tool_result(
            await c.call_tool(
                "get_skill", {"name": "neutralino-rpc", "path": "references/errors-and-limits.md"}
            )
        )
        p.check(
            sc,
            gs["sha256"] == sha(canonical["neutralino-rpc/references/errors-and-limits.md"]),
            "get_skill hash",
        )

        ins = tool_result(await c.call_tool("inspect_project", {"project": "app"}))
        rev = ins["revision"]
        p.check(sc, ins["ok"] and rev >= 1, str(ins))
        p.check(
            sc, tool_result(await c.call_tool("validate", {"project": "app"}))["valid"], "validate"
        )
        req = {
            **json.loads((REPO / "final-cycle/fixtures/example-command.json").read_text("utf-8")),
            "expected_revision": rev,
        }
        r = tool_result(await c.call_tool("apply_commands", {"project": "app", "request": req}))
        p.check(sc, code(r) == "PERMISSION_DENIED", f"write without --allow-write: {r}")
        after = tool_result(await c.call_tool("inspect_project", {"project": "app"}))["revision"]
        p.check(sc, after == rev, "revision moved on a refused write")

        denied = [
            ("inspect_project", {"project": "../outside"}),
            ("inspect_project", {"project": str(p.tmp / "outside")}),
            ("inspect_project", {"project": "app/../../outside"}),
            ("inspect_project", {"project": "C:\\Windows"}),
            ("read_project_source", {"project": "app", "path": "../../outside/secret.txt"}),
            ("read_project_source", {"project": "app", "path": "/etc/hosts"}),
            ("read_project_source", {"project": "app", "path": "design/project.json:stream"}),
            ("get_skill", {"name": "neutralino-ui", "path": "../neutralino-rpc/SKILL.md"}),
        ]
        for name, a in (
            ("escape", ("inspect_project", {"project": "escape"})),
            ("linked", ("read_project_source", {"project": "app", "path": "linked/secret.txt"})),
            ("leak", ("read_project_source", {"project": "app", "path": "leak.txt"})),
        ):
            if p.links.get(name):
                denied.append(a)
        for name, a in denied:
            r = tool_result(await c.call_tool(name, a))
            p.check(sc, code(r) == "PERMISSION_DENIED", f"{name} {a} -> {r}")
            p.counts[sc]["escapes_denied"] = p.counts[sc].get("escapes_denied", 0) + (
                code(r) == "PERMISSION_DENIED"
            )
        for uri in ("file:///etc/passwd", "skill://neutralino-ui/../../etc/passwd"):
            try:
                await c.read_resource(uri)
                refused = False
            except mcp.MCPError:
                refused = True
            p.check(sc, refused, f"resource {uri} was served")
        r = tool_result(await c.call_tool("noise_probe", {}))
        p.check(sc, r["ok"], "noise probe")
        p.check(
            sc, tool_result(await c.call_tool("list_skills", {}))["ok"], "session alive after noise"
        )
    p.check_stdout(sc, files, noise=True)


async def write_session(p: Probe, mode: str) -> None:
    sc = f"write/{mode}"
    project = f"w-{mode}"
    p.new_project(project)
    params, files = p.params(f"write-{mode}", "--allow-write")
    base = json.loads((REPO / "final-cycle/fixtures/example-command.json").read_text("utf-8"))
    async with Client(params, mode=mode, read_timeout_seconds=60) as c:

        async def apply(req: dict[str, Any]) -> dict[str, Any]:
            return tool_result(
                await c.call_tool("apply_commands", {"project": project, "request": req})
            )

        rev = tool_result(await c.call_tool("inspect_project", {"project": project}))["revision"]
        req = {**base, "expected_revision": rev}
        first = await apply(req)
        p.check(sc, first["ok"] and first["revision"] == rev + 1, str(first))
        p.check(sc, await apply(req) == first, "idempotent replay differs")
        diff = {
            **req,
            "commands": [
                {"op": "update_props", "page": "main", "node": "run", "props": {"label": "other"}}
            ],
        }
        p.check(sc, code(await apply(diff)) == "CONFLICT", "token reuse")
        p.check(
            sc,
            code(await apply({**diff, "transaction_id": "t-stale"})) == "STALE_REVISION",
            "stale",
        )
        bad = {
            **req,
            "transaction_id": "t-bad",
            "expected_revision": rev + 1,
            "commands": [{"op": "explode"}],
        }
        p.check(sc, code(await apply(bad)) == "INVALID_ARGUMENT", "unknown op")
        nf = {**bad, "commands": [{"op": "remove_node", "page": "main", "node": "nope"}]}
        p.check(sc, code(await apply(nf)) == "NOT_FOUND", "missing node")
        ins = tool_result(await c.call_tool("inspect_project", {"project": project}))
        p.check(sc, ins["revision"] == rev + 1, "final revision")
        esc = tool_result(
            await c.call_tool("apply_commands", {"project": "../outside", "request": req})
        )
        p.check(sc, code(esc) == "PERMISSION_DENIED", "write escape")
    p.check_stdout(sc, files, noise=False)


async def skills_ext_session(p: Probe, mode: str, client_ad: bool) -> None:
    sc = f"skills_ext/{mode}/client_ad={client_ad}"
    params, files = p.params(f"skillsext-{mode}-{int(client_ad)}", "--skills-extension")
    ext = [advertise(SKILLS_EXT)] if client_ad else None
    async with Client(params, mode=mode, extensions=ext, read_timeout_seconds=60) as c:
        await _ext_checks(p, sc, c, mode, client_ad)
    p.check_stdout(sc, files, noise=False)


async def _ext_checks(p: Probe, sc: str, c: Client, mode: str, client_ad: bool) -> None:
    caps = c.server_capabilities.extensions or {}
    p.facts[f"skills_ext_{mode}_ad{int(client_ad)}_server_extensions"] = caps
    if mode == "legacy":  # 2025-11-25 has no capabilities.extensions: must not be served
        p.check(sc, SKILLS_EXT not in caps, f"advertised on a legacy handshake: {caps}")
        try:
            await c.session.send_request(SkillsList(), ANY)
            err = None
        except mcp.MCPError as e:
            err = e.error.code
        p.check(sc, err == -32601, f"skills/list on legacy -> {err}")
        return
    p.check(sc, SKILLS_EXT in caps, f"server did not advertise {SKILLS_EXT}: {caps}")
    lst = await c.session.send_request(SkillsList(), ANY)
    skills = lst.get("skills", [])
    p.check(sc, len(skills) == 9, f"skills/list returned {len(skills)}")
    res = {str(r.uri): r for r in await all_resources(c)}
    ok = 0
    for s in skills:
        for f in s["resources"]:
            ok += res[f["uri"]].meta["neutralino/sha256"] == f["digest"].removeprefix("sha256:")  # type: ignore[index]
    total = sum(len(s["resources"]) for s in skills)
    p.check(sc, ok == total, f"manifest digests {ok}/{total}")
    got = await c.session.send_request(
        SkillsGet(params={"uri": "skill://neutralino-ui/SKILL.md"}), ANY
    )
    p.check(sc, got["skill"]["frontmatter"]["name"] == "neutralino-ui", "skills/get")
    try:
        await c.session.send_request(SkillsGet(params={"uri": "skill://nope/SKILL.md"}), ANY)
        err = None
    except mcp.MCPError as e:
        err = e.error.code
    p.check(sc, err == -32602, f"unknown skill error {err}")


async def legacy_without_extension(p: Probe) -> None:
    """Without --skills-extension nothing is advertised and skills/list is unknown."""
    sc = "skills_ext/off"
    params, files = p.params("noext")
    async with Client(params, mode="auto", read_timeout_seconds=60) as c:
        caps = c.server_capabilities.extensions or {}
        p.check(sc, SKILLS_EXT not in caps, "advertised without --skills-extension")
        try:
            await c.session.send_request(SkillsList(), ANY)
            err = None
        except mcp.MCPError as e:
            err = e.error.code
        p.check(sc, err == -32601, f"skills/list without extension -> {err}")
    p.check_stdout(sc, files, noise=False)


async def negative_control(p: Probe) -> None:
    """Output before the SDK claims fd 1 must be caught by the stdout check."""
    sc = "negative_control_early_print"
    params, files = p.params("negative", "--noise-before-serve")
    async with Client(params, mode="auto", read_timeout_seconds=60) as c:
        alive = tool_result(await c.call_tool("list_skills", {}))["ok"]
    lines = files["stdout"].read_bytes().splitlines()
    bad = [ln for ln in lines if not ln.startswith(b"{")]
    p.check(sc, bad == [b"NOISE-EARLY marker"], f"control not detected: {bad}")
    p.facts["negative_control_client_survived"] = alive


async def run(p: Probe) -> None:
    p.new_project("app")
    out = p.tmp / "outside"
    p.link("escape", p.ws / "escape", out, directory=True)
    p.link("linked", p.ws / "app" / "linked", out, directory=True)
    p.link("leak", p.ws / "app" / "leak.txt", out / "secret.txt", directory=False)
    for mode in ("legacy", "auto"):
        await readonly_session(p, mode)
        await write_session(p, mode)
        for ad in (False, True):
            await skills_ext_session(p, mode, ad)
    await legacy_without_extension(p)
    await negative_control(p)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tmp", type=Path, default=None)
    ap.add_argument("--trace-dir", type=Path, default=None)
    a = ap.parse_args()
    tmp = Path(tempfile.mkdtemp(prefix="npmcp-", dir=a.tmp))
    trace_dir = a.trace_dir or (tmp / "traces")
    trace_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    p = Probe(tmp, trace_dir)
    try:
        asyncio.run(run(p))
    except Exception as e:  # report, do not hide
        p.failures.append(f"aborted: {type(e).__name__}: {e}")
        raise
    finally:
        summary = {
            "platform": platform.platform(),
            "python": sys.version.split()[0],
            "mcp": __import__("importlib.metadata").metadata.version("mcp"),
            "seconds": round(time.perf_counter() - t0, 1),
            "links_tested": p.links,
            "facts": p.facts,
            "counts": p.counts,
            "failures": p.failures,
        }
        print(json.dumps(summary, indent=1, default=str))
        shutil.rmtree(tmp / "workspace", ignore_errors=True)
    return 1 if p.failures else 0


if __name__ == "__main__":
    sys.exit(main())
