"""F00-06 transaction probe: crash injection, recovery, stale/concurrent/idempotent writes, locks.

Run: ``python -I tx_test.py [--repeat N] [--rounds N] [--tmp DIR]`` (Linux or Windows).
Every child is a real subprocess (no fork); kills use ``Popen.kill()``
(SIGKILL on POSIX, TerminateProcess on Windows). Prints one JSON summary and
exits 1 if any check failed.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import projlock  # noqa: E402
import service  # noqa: E402
from txn import POINTS, read_state, sha256  # noqa: E402

REPO = HERE.parents[4]
DESIGN = json.loads((REPO / "final-cycle/fixtures/example-design.json").read_text("utf-8"))
MANAGED = (service.DESIGN, service.MANIFEST, service.GENERATED)
EXTERNAL = b"# edited by an external editor\n"
CHILD = [sys.executable, "-I", str(HERE / "tx_child.py")]


def request(rev: int, token: str, label: str) -> dict[str, Any]:
    return {
        "project_id": DESIGN["project_id"],
        "expected_revision": rev,
        "transaction_id": token,
        "commands": [
            {"op": "update_props", "page": "main", "node": "run", "props": {"label": label}}
        ],
    }


class Probe:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.failures: list[str] = []
        self.counts: dict[str, dict[str, int]] = {}

    def count(self, scenario: str, key: str) -> None:
        self.counts.setdefault(scenario, {}).setdefault(key, 0)
        self.counts[scenario][key] += 1

    def check(self, scenario: str, cond: bool, what: str) -> bool:
        self.count(scenario, "pass" if cond else "fail")
        if not cond:
            self.failures.append(f"{scenario}: {what}")
        return cond

    def project(self) -> tuple[Path, str]:
        ws = self.tmp / uuid.uuid4().hex[:10]
        ws.mkdir()
        r = service.create_project(ws, "app", DESIGN, allow_write=True)
        assert r["ok"], r
        return ws, "app"

    @staticmethod
    def disk(ws: Path, project: str) -> dict[str, str | None]:
        root = ws / project
        out: dict[str, str | None] = {}
        for rel in MANAGED:
            p = root / rel
            out[rel] = sha256(p.read_bytes()) if p.exists() else None
        return out

    def spawn_apply(
        self,
        ws: Path,
        project: str,
        req: dict[str, Any],
        env: dict[str, str],
        go: Path | None = None,
    ):
        f = self.tmp / f"req-{uuid.uuid4().hex}.json"
        f.write_text(json.dumps(req), "utf-8")
        args = [*CHILD, "apply", str(ws), project, str(f)] + ([str(go)] if go else [])
        return subprocess.Popen(
            args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env
        )


def read_line(proc: subprocess.Popen[str], prefix: str, timeout: float = 30.0) -> str:
    # readline() blocks; the child prints its marker within milliseconds or dies,
    # so a dead child (EOF) is the failure path, and the deadline is a guard.
    deadline = time.monotonic() + timeout
    assert proc.stdout is not None
    while time.monotonic() < deadline:
        line = proc.stdout.readline()
        if not line:
            err = proc.stderr.read() if proc.stderr else ""
            raise RuntimeError(f"child exited ({proc.wait()}) before {prefix}: {err}")
        if line.startswith(prefix):
            return line[len(prefix) :].strip()
    raise TimeoutError(prefix)


# ---------------------------------------------------------------- scenarios
def reference_generation(p: Probe) -> dict[str, str | None]:
    ws, prj = p.project()
    r = service.apply_commands(ws, prj, request(1, "ref", "Generate report"), allow_write=True)
    assert r["ok"], r
    return p.disk(ws, prj)


def kill_matrix(p: Probe, repeat: int) -> None:
    new_gen = reference_generation(p)
    for point in POINTS:
        for variant in ("clean", "external_edit"):
            sc = f"kill@{point}/{variant}"
            for _ in range(repeat):
                ws, prj = p.project()
                old_gen = p.disk(ws, prj)
                req = request(1, f"tx-{uuid.uuid4().hex}", "Generate report")
                env = {**os.environ, "NPTX_PAUSE_AT": point}
                proc = p.spawn_apply(ws, prj, req, env)
                read_line(proc, "REACHED ")
                proc.kill()  # SIGKILL / TerminateProcess
                proc.wait(timeout=30)
                before = p.disk(ws, prj)
                pre = "old" if before == old_gen else "new" if before == new_gen else "mixed"
                p.count(sc, f"on_disk_before_recovery_{pre}")
                if variant == "external_edit":
                    (ws / prj / service.DESIGN).write_bytes(EXTERNAL)
                rec = service.recover_project(ws, prj, allow_write=True)
                p.check(sc, rec["ok"], f"recover failed {rec}")
                actions = [r["action"] for r in rec["recovered"]]
                state = read_state(ws / prj)
                disk = p.disk(ws, prj)
                if variant == "clean":
                    gen = "old" if disk == old_gen else "new" if disk == new_gen else "MIXED"
                    p.count(sc, f"generation_{gen}")
                    want_rev = 1 if gen == "old" else 2
                    p.check(sc, gen != "MIXED", f"mixed generation {disk}")
                    p.check(
                        sc, state["revision"] == want_rev, f"revision {state['revision']} for {gen}"
                    )
                    p.check(
                        sc,
                        not (ws / prj / ".neutralino/txn").exists()
                        or not any((ws / prj / ".neutralino/txn").iterdir()),
                        "journal left behind",
                    )
                    retry = service.apply_commands(ws, prj, req, allow_write=True)
                    p.check(sc, retry["ok"] and retry["revision"] == 2, f"retry {retry}")
                    p.check(sc, read_state(ws / prj)["revision"] == 2, "not exactly once")
                    p.check(sc, p.disk(ws, prj) == new_gen, "retry did not produce new generation")
                else:
                    ext = (ws / prj / service.DESIGN).read_bytes()
                    p.check(sc, ext == EXTERNAL, "recovery overwrote the external edit")
                    others = {k: v for k, v in disk.items() if k != service.DESIGN}
                    og = {k: v for k, v in old_gen.items() if k != service.DESIGN}
                    ng = {k: v for k, v in new_gen.items() if k != service.DESIGN}
                    gen = "old" if others == og else "new" if others == ng else "MIXED"
                    p.count(sc, f"others_{gen}")
                    p.check(sc, gen != "MIXED", f"other files mixed {others}")
                    blocked = "blocked" in actions
                    p.count(
                        sc,
                        "recovery_reported_conflict"
                        if blocked
                        else "recovery_no_journal_or_committed",
                    )
                    retry = service.apply_commands(ws, prj, req, allow_write=True)
                    conflict = not retry["ok"] and retry["error"]["code"] == "CONFLICT"
                    replay = retry["ok"] and read_state(ws / prj)["revision"] == 2 and gen == "new"
                    # A retry may only succeed as a replay of the already published commit.
                    p.check(sc, conflict or replay, f"retry after external edit {retry}")
                    p.count(sc, "retry_conflict" if conflict else "retry_replayed_published")
                    p.check(
                        sc,
                        (ws / prj / service.DESIGN).read_bytes() == EXTERNAL,
                        "retry overwrote the edit",
                    )
                    p.check(
                        sc,
                        blocked
                        or conflict
                        or service.inspect_project(ws, prj)["files"][service.DESIGN]["status"]
                        == "modified",
                        "edit not detected",
                    )


def stale(p: Probe, repeat: int) -> None:
    for i in range(repeat):
        ws, prj = p.project()
        r = service.apply_commands(ws, prj, request(0, f"s{i}", "x"), allow_write=True)
        p.check("stale_revision", not r["ok"] and r["error"]["code"] == "STALE_REVISION", str(r))


def concurrent(p: Probe, rounds: int) -> None:
    for i in range(rounds):
        ws, prj = p.project()
        go = p.tmp / f"go-{uuid.uuid4().hex}"
        procs = [
            p.spawn_apply(ws, prj, request(1, f"c{i}-{k}", f"label {k}"), dict(os.environ), go)
            for k in range(2)
        ]
        for pr in procs:
            read_line(pr, "READY")
        go.write_text("go")
        results = [json.loads(read_line(pr, "RESULT ")) for pr in procs]
        for pr in procs:
            pr.wait(timeout=30)
        oks = [r for r in results if r["ok"]]
        codes = sorted(r["error"]["code"] for r in results if not r["ok"])
        p.check("concurrent_writers", len(oks) == 1 and codes == ["STALE_REVISION"], str(results))
        p.check("concurrent_writers", read_state(ws / prj)["revision"] == 2, "revision")


def idempotency(p: Probe, repeat: int) -> None:
    for i in range(repeat):
        ws, prj = p.project()
        req = request(1, f"i{i}", "once")
        a = service.apply_commands(ws, prj, req, allow_write=True)
        b = service.apply_commands(ws, prj, req, allow_write=True)
        p.check("idempotent_same_request", a["ok"] and a == b, f"{a} != {b}")
        p.check("idempotent_same_request", read_state(ws / prj)["revision"] == 2, "applied twice")
        c = service.apply_commands(ws, prj, request(1, f"i{i}", "different"), allow_write=True)
        p.check("idempotent_token_reuse", not c["ok"] and c["error"]["code"] == "CONFLICT", str(c))


def external_edit(p: Probe, repeat: int) -> None:
    for i in range(repeat):
        ws, prj = p.project()
        target = ws / prj / service.GENERATED
        target.write_bytes(EXTERNAL)
        r = service.apply_commands(ws, prj, request(1, f"e{i}", "x"), allow_write=True)
        p.check(
            "external_edit_detected",
            not r["ok"]
            and r["error"]["code"] == "CONFLICT"
            and r["error"]["details"]["path"] == service.GENERATED,
            str(r),
        )
        p.check("external_edit_detected", target.read_bytes() == EXTERNAL, "overwritten")
        p.check("external_edit_detected", read_state(ws / prj)["revision"] == 1, "revision moved")
        st = service.inspect_project(ws, prj)["files"][service.GENERATED]["status"]
        p.check("external_edit_detected", st == "modified", st)


def locks(p: Probe, repeat: int) -> None:
    for _ in range(repeat):
        for kind in ("os", "excl"):
            root = p.tmp / f"lock-{uuid.uuid4().hex[:8]}"
            root.mkdir()
            holder = subprocess.Popen(
                [*CHILD, "hold", kind, str(root)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            read_line(holder, "HELD")
            lk = (
                projlock.ProjectLock(root, 0.3)
                if kind == "os"
                else projlock.ExclusiveFileLock(root, 0.3)
            )
            try:
                lk.acquire()
                blocked, owner = False, None
                lk.release()
            except projlock.LockTimeout as e:
                blocked, owner = True, e.owner
            sc = f"lock_{kind}"
            p.check(sc, blocked, "second acquirer was not blocked while held")
            p.check(sc, bool(owner) and owner.get("pid") == holder.pid, f"owner record {owner}")
            holder.kill()
            holder.wait(timeout=30)
            lk = (
                projlock.ProjectLock(root, 5.0)
                if kind == "os"
                else projlock.ExclusiveFileLock(root, 0.5)
            )
            t0 = time.perf_counter()
            try:
                lk.acquire()
                lk.release()
                got = True
            except projlock.LockTimeout:
                got = False
            ms = (time.perf_counter() - t0) * 1000
            if kind == "os":
                p.check(sc, got, "lock not released by the kernel after kill")
                p.counts[sc]["max_reacquire_ms"] = max(
                    p.counts[sc].get("max_reacquire_ms", 0), round(ms)
                )
            else:
                p.count(sc, "stale_after_kill" if not got else "not_stale")
                b = projlock.ExclusiveFileLock(root, 0.5, break_stale=True)
                b.acquire()
                b.release()
                p.check(sc, b.broke_stale == 1, "PID-liveness stale break failed")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--rounds", type=int, default=20)
    ap.add_argument("--tmp", type=Path, default=None)
    a = ap.parse_args()
    tmp = Path(tempfile.mkdtemp(prefix="nptx-", dir=a.tmp))
    p = Probe(tmp)
    t0 = time.perf_counter()
    try:
        kill_matrix(p, a.repeat)
        stale(p, a.repeat)
        concurrent(p, a.rounds)
        idempotency(p, a.repeat)
        external_edit(p, a.repeat)
        locks(p, a.repeat)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    summary = {
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "lock": projlock.LOCK_KIND,
        "seconds": round(time.perf_counter() - t0, 1),
        "counts": p.counts,
        "failures": p.failures,
    }
    print(json.dumps(summary, indent=1))
    return 1 if p.failures else 0


if __name__ == "__main__":
    sys.exit(main())
