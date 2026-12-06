"""Development jobs (F06-03) with real processes: run, test, build, cancel
escalation of the job's own group, bounded logs, redaction, reaped pids."""

from __future__ import annotations

import os
import signal
import sys
import time
from pathlib import Path

import pytest

from neutralino.development import jobs as jobs_mod
from neutralino.development.jobs import JobManager, command, redact
from neutralino.errors import RpcError

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")
PY = sys.executable


def _until(fn, what: str, timeout: float = 15.0):  # type: ignore[no-untyped-def]
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting for {what}")


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    stat = Path(f"/proc/{pid}/stat")
    try:
        return stat.read_text("utf-8").split(")")[1].split()[0] != "Z"
    except OSError:
        return False


def _texts(m: JobManager, job_id: str) -> list[str]:
    return [x["text"] for x in m.log(job_id, 0)["lines"]]


def test_commands_use_uv_with_the_project_or_this_interpreter(tmp_path: Path) -> None:
    root = tmp_path
    assert command("run", root) == ["uv", "run", "--project", str(root), "app.py"]
    assert command("test", root) == ["uv", "run", "--project", str(root), "pytest", "-q"]
    assert command("build", root)[-2:] == ["neutralino", "build"]
    assert command("watch", root)[-3:] == ["neutralino", "run", "--watch"]
    assert command("test", root, "current") == [PY, "-m", "pytest", "-q"]
    assert command("run", root, "current") == [PY, "app.py"]
    with pytest.raises(ValueError):
        command("release", root)


@pytest.mark.parametrize("kind", ["build", "watch"])
def test_current_interpreter_jobs_reach_the_neutralino_cli(kind: str, tmp_path: Path) -> None:
    """``python -m neutralino`` must be the CLI: a build or watch job in a
    folder that is no project gets past argument parsing to the CLI's own
    check of the entry point."""
    m = JobManager(interpreter="current")
    job = m.start(kind, tmp_path)
    done = m.wait(job["id"], 60)
    text = "\n".join(line["text"] for line in m.log(job["id"])["lines"])
    assert done["exit_code"] not in (None, 0), text
    assert "No module named" not in text and "__main__" not in text, text
    assert "usage:" not in text, text  # not an argument error either
    assert f"error: entry point {tmp_path.resolve() / 'app.py'} not found" in text, text


def test_a_job_logs_both_streams_in_order_and_records_its_exit(tmp_path: Path) -> None:
    m = JobManager()
    code = "import sys\nprint('one')\nprint('two', file=sys.stderr)\nraise SystemExit(4)\n"
    job = m.start("test", tmp_path, [PY, "-c", code])
    assert job["status"] == "running" and job["kind"] == "test"
    done = m.wait(job["id"], 15)
    assert done["status"] == "failed" and done["exit_code"] == 4 and done["duration"] >= 0
    log = m.log(job["id"], 0)
    streams = {x["text"]: x["stream"] for x in log["lines"]}
    assert streams == {"one": "stdout", "two": "stderr"}
    assert [x["seq"] for x in log["lines"]] == [0, 1] and log["next"] == 2
    assert m.log(job["id"], 2)["lines"] == [] and m.log(job["id"], 2)["next"] == 2
    assert m.log(job["id"], 1)["lines"][0]["text"] in ("one", "two")
    assert [j["id"] for j in m.list()] == [job["id"]]


def test_log_is_bounded_and_counts_dropped_lines(tmp_path: Path) -> None:
    m = JobManager(keep_lines=50, keep_bytes=10_000)
    code = "for i in range(5000): print(f'line {i}')\nprint('x' * 20000)\n"
    job = m.start("run", tmp_path, [PY, "-c", code])
    m.wait(job["id"], 30)
    log = m.log(job["id"], 0)
    assert len(log["lines"]) <= 50 and log["dropped"] > 0
    assert m.buffered_bytes(job["id"]) <= 10_000
    assert all(len(x["text"]) <= jobs_mod.LINE_MAX for x in log["lines"])
    assert len(m.tail(job["id"], 100)) <= 100


def test_secrets_are_redacted_from_the_log_and_argv(tmp_path: Path) -> None:
    m = JobManager()
    code = (
        "import os\n"
        "print('token=abc123secret')\n"
        "print('Authorization: Bearer abcdefghijkl')\n"
        "print('ghp_' + 'A' * 36)\n"
        "print('env', os.environ['MY_API_TOKEN'])\n"
    )
    job = m.start(
        "run",
        tmp_path,
        [PY, "-c", code, "--password=hunter22"],
        env={"MY_API_TOKEN": "s3cr3tvalue"},
    )
    m.wait(job["id"], 15)
    text = "\n".join(_texts(m, job["id"]))
    for secret in ("abc123secret", "abcdefghijkl", "A" * 36, "s3cr3tvalue"):
        assert secret not in text
    assert "token=***" in text and "env ***" in text
    assert "hunter22" not in " ".join(m.get(job["id"])["argv"])
    assert redact("plain words stay") == "plain words stay"


@pytest.mark.parametrize(
    ("line", "secret"),
    [
        ('{"token": "tok-value-1"}', "tok-value-1"),
        ("{'password': 'pw-value-2'}", "pw-value-2"),
        ('"api_key":"ak-value-3"', "ak-value-3"),
        ("run --token tok-value-4 now", "tok-value-4"),
        ("run --password pw-value-5", "pw-value-5"),
        ("run --api-key ak-value-6", "ak-value-6"),
        ("STRIPE_KEY=sk-value-7", "sk-value-7"),
        ("PRIVATE_KEY=pk-value-8", "pk-value-8"),
        ("export AWS_SECRET_ACCESS_KEY=aws-value-9", "aws-value-9"),
    ],
)
def test_redaction_shapes(line: str, secret: str) -> None:
    out = redact(line)
    assert secret not in out and jobs_mod.MASK in out, out


def test_redaction_keeps_ordinary_words() -> None:
    for text in ("keyboard=us", "the key = value of it", "--tokenizer fast", "monkey=1"):
        assert redact(text) == text


def test_short_env_secrets_of_four_characters_are_redacted(tmp_path: Path) -> None:
    secrets = jobs_mod._env_secrets(  # pyright: ignore[reportPrivateUsage]
        {
            "APP_TOKEN": "abcd",
            "DB_PASSWORD": "xyz",
            "PATH": "/usr/bin",
            "DEPLOY_KEY": "k3y9",
            "USE_API_KEY": "true",
        }
    )
    assert set(secrets) == {"abcd", "k3y9"}  # 3 characters would mask ordinary text


def test_argv_secret_flag_values_are_masked(tmp_path: Path) -> None:
    m = JobManager()
    job = m.start("run", tmp_path, [PY, "-c", "pass", "--token", "tok-value-x", "--api-key", "kk1"])
    m.wait(job["id"], 15)
    argv = m.get(job["id"])["argv"]
    assert "tok-value-x" not in argv and "kk1" not in argv
    assert argv[-4:] == ["--token", jobs_mod.MASK, "--api-key", jobs_mod.MASK]


def test_a_secret_is_never_split_by_the_line_limit(tmp_path: Path) -> None:
    pad = jobs_mod.LINE_MAX - 3
    code = f"import sys\nsys.stdout.write('x' * {pad} + 'token=SPLITSECRET99' + 'y' * 10)\n"
    m = JobManager()
    job = m.start("run", tmp_path, [PY, "-c", code], env={"MY_TOKEN": "zzENVSECRETzz"})
    m.wait(job["id"], 15)
    text = "".join(_texts(m, job["id"]))
    assert "SPLITSECRET99"[:5] not in text and "ECRET99" not in text, text[-60:]
    code2 = (
        f"import os, sys\nsys.stdout.write('x' * {jobs_mod.LINE_MAX - 4}"
        " + os.environ['MY_TOKEN'] + '\\n')\n"
    )
    job2 = m.start("run", tmp_path, [PY, "-c", code2], env={"MY_TOKEN": "zzENVSECRETzz"})
    m.wait(job2["id"], 15)
    text2 = "".join(_texts(m, job2["id"]))
    assert "zzEN" not in text2 and "SECRETzz" not in text2


def test_a_secret_is_never_split_by_the_unterminated_line_cap(tmp_path: Path) -> None:
    # One write: the pattern secret straddles LINE_CAP in a single buffer.
    cap = jobs_mod.LINE_CAP
    code = f"import sys\nsys.stdout.write('x' * {cap - 8} + 'token=CAPSECRET77' + 'y' * {cap})\n"
    m = JobManager(keep_bytes=4 * cap)  # the whole output stays in the log
    job = m.start("run", tmp_path, [PY, "-c", code])
    assert m.wait(job["id"], 15)["exit_code"] == 0
    text = "".join(_texts(m, job["id"]))
    assert "CAPSE" not in text and "ECRET77" not in text and jobs_mod.MASK in text
    # Two writes: the env secret is cut by the pipe read, then by LINE_CAP.
    code2 = (
        "import os, sys, time\ns = os.environ['MY_TOKEN']\n"
        f"sys.stdout.write('x' * {cap - 4} + s[:6]); sys.stdout.flush(); time.sleep(0.3)\n"
        f"sys.stdout.write(s[6:] + 'y' * {cap})\n"
    )
    job2 = m.start("run", tmp_path, [PY, "-c", code2], env={"MY_TOKEN": "zzENVSECRETzz"})
    assert m.wait(job2["id"], 15)["exit_code"] == 0
    text2 = "".join(_texts(m, job2["id"]))
    assert "zzENV" not in text2 and "SECRETzz" not in text2 and jobs_mod.MASK in text2
    assert len(text2) == 2 * cap - 4 + len(jobs_mod.MASK)  # nothing else lost


def test_safe_cut_keeps_characters_and_secrets_whole() -> None:
    cut = jobs_mod._safe_cut  # pyright: ignore[reportPrivateUsage]
    assert cut(b"ab\xc3\xa9cd", 3, ()) == 4  # never inside the two-byte "e acute"
    assert cut(b"xx sEcReT yy", 5, ("sEcReT",)) == 3  # moved to the secret's start
    assert cut(b"sEcReT yy", 2, ("sEcReT",)) == 6  # at the start: moved to its end
    assert cut(b"plain words here", 5, ()) == 5


def test_cancel_interrupts_the_whole_group_first(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text(
        "import subprocess, sys, time\n"
        "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
        "open('child.pid', 'w').write(str(c.pid))\n"
        "try:\n    print('ready', flush=True); time.sleep(120)\n"
        "except KeyboardInterrupt:\n    print('interrupted', flush=True); raise SystemExit(130)\n",
        encoding="utf-8",
    )
    m = JobManager(interpreter="current")
    job = m.start("run", tmp_path)
    _until(lambda: "ready" in _texts(m, job["id"]), "ready")
    child = int(_until(lambda: (tmp_path / "child.pid").read_text("utf-8"), "child pid"))
    done = m.cancel(job["id"])
    assert done["status"] == "cancelled" and done["exit_code"] == 130
    assert "interrupted" in _texts(m, job["id"])
    _until(lambda: not _alive(child), "the child to end")


def test_cancel_escalates_to_sigkill_when_signals_are_ignored(tmp_path: Path) -> None:
    code = (
        "import signal, time\n"
        "signal.signal(signal.SIGINT, signal.SIG_IGN)\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "print('ready', flush=True)\ntime.sleep(120)\n"
    )
    m = JobManager(grace=0.5)
    job = m.start("run", tmp_path, [PY, "-c", code])
    _until(lambda: "ready" in _texts(m, job["id"]), "ready")
    done = m.cancel(job["id"])
    assert done["exit_code"] == -signal.SIGKILL and done["status"] == "cancelled"


def test_an_ended_job_is_never_signalled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    m = JobManager()
    job = m.start("run", tmp_path, [PY, "-c", "pass"])
    m.wait(job["id"], 15)
    sent: list[tuple[int, int]] = []
    monkeypatch.setattr(os, "killpg", lambda pid, sig: sent.append((pid, sig)))
    assert m.cancel(job["id"])["status"] == "succeeded"
    m.close()
    assert sent == []


_ORPHAN = ["sh", "-c", "sleep 30 & echo child=$!; exit 0"]


def _orphan_job(m: JobManager, root: Path) -> tuple[dict[str, object], int]:
    """A job whose leader exits at once while its grandchild keeps running
    and holds the job's stdout."""
    job = m.start("run", root, list(_ORPHAN))
    line = _until(
        lambda: next((t for t in _texts(m, job["id"]) if t.startswith("child=")), None), "child"
    )
    child = int(line.split("=", 1)[1])
    _until(lambda: not _alive(job["pid"]), "the leader to exit")
    assert _alive(child)
    return job, child


def test_cancel_kills_a_grandchild_that_outlives_the_leader(tmp_path: Path) -> None:
    m = JobManager(grace=0.5)
    job, child = _orphan_job(m, tmp_path)
    assert m.get(job["id"])["status"] == "running"  # the group still holds its output
    done = m.cancel(job["id"])
    _until(lambda: not _alive(child), "the grandchild to end")
    assert done["status"] == "cancelled" and done["exit_code"] is not None


def test_close_kills_a_grandchild_that_outlives_the_leader(tmp_path: Path) -> None:
    m = JobManager(grace=0.5)
    job, child = _orphan_job(m, tmp_path)
    m.close()
    _until(lambda: not _alive(child), "the grandchild to end")
    assert m.get(job["id"])["exit_code"] is not None


def test_leftovers_holding_the_output_are_swept_after_the_linger(tmp_path: Path) -> None:
    m = JobManager(grace=0.5, linger=0.5)
    job, child = _orphan_job(m, tmp_path)
    done = m.wait(job["id"], 15)
    assert done["exit_code"] == 0 and done["status"] == "succeeded"
    _until(lambda: not _alive(child), "the grandchild to be swept")


@pytest.mark.slow
def test_a_test_job_runs_uv_for_a_generated_project_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real default command, ``uv run --project ROOT pytest -q``, for a
    generated project: offline, the SDK from this checkout (a
    ``[tool.uv.sources]`` path entry the test adds), packages from the uv
    cache."""
    import shutil

    from tests.unit.test_apptemplates import _uv_env, generate  # pyright: ignore[reportPrivateUsage]

    if shutil.which("uv") is None:
        pytest.skip("BLOCKED: uv is not installed")
    # keep UV_CACHE_DIR: offline, the packages come from the cache this session uses
    for var in [
        k for k in os.environ if (k.startswith("UV_") and k != "UV_CACHE_DIR") or k == "VIRTUAL_ENV"
    ]:
        monkeypatch.delenv(var)
    dest = generate(tmp_path, "script-gui")
    m = JobManager()  # interpreter "uv"
    job = m.start("test", dest, env=_uv_env(tmp_path))
    assert job["argv"][:4] == ["uv", "run", "--project", str(dest.resolve())]
    done = m.wait(job["id"], 600)
    text = "\n".join(_texts(m, job["id"]))
    assert done["status"] == "succeeded", text[-4000:]
    assert " passed" in text and " failed" not in text, text[-2000:]


def test_build_job_reports_artifacts_with_sha256(tmp_path: Path) -> None:
    code = (
        "import pathlib\n"
        "d = pathlib.Path('dist/app'); d.mkdir(parents=True)\n"
        "(d / 'run.sh').write_text('echo hi')\n"
        "pathlib.Path('dist/app.zip').write_bytes(b'zip')\n"
    )
    m = JobManager()
    job = m.start("build", tmp_path, [PY, "-c", code])
    done = m.wait(job["id"], 15)
    arts = {Path(a["path"]).name: a for a in done["artifacts"]}
    assert set(arts) == {"app", "app.zip"}
    assert arts["app"]["files"] == 1 and len(arts["app.zip"]["sha256"]) == 64
    import hashlib

    assert arts["app.zip"]["sha256"] == hashlib.sha256(b"zip").hexdigest()


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root reads mode 000")
def test_an_unreadable_artifact_is_reported_and_the_build_still_ends(tmp_path: Path) -> None:
    code = (
        "import os, pathlib\n"
        "d = pathlib.Path('dist/app'); d.mkdir(parents=True)\n"
        "(d / 'locked.bin').write_bytes(b'x'); os.chmod(d / 'locked.bin', 0)\n"
        "pathlib.Path('dist/one.bin').write_bytes(b'x'); os.chmod('dist/one.bin', 0)\n"
        "pathlib.Path('dist/ok.zip').write_bytes(b'zip')\n"
    )
    m = JobManager()
    job = m.start("build", tmp_path, [PY, "-c", code])
    try:
        done = m.wait(job["id"], 15)
    finally:
        for f in (tmp_path / "dist/app/locked.bin", tmp_path / "dist/one.bin"):
            if f.exists():
                f.chmod(0o600)
    assert done["status"] == "succeeded" and done["exit_code"] == 0, done
    arts = {Path(a["path"]).name: a for a in done["artifacts"]}
    assert set(arts) == {"app", "one.bin", "ok.zip"}
    assert arts["ok.zip"]["sha256"] and "error" not in arts["ok.zip"]
    for name, bad in (("app", "locked.bin"), ("one.bin", "one.bin")):
        assert arts[name]["sha256"] is None and bad in arts[name]["error"], arts[name]
    log = "\n".join(_texts(m, job["id"]))
    assert "locked.bin" in log and "one.bin" in log, log


def test_a_vanishing_artifact_is_reported_and_the_build_still_ends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def gone(path: Path) -> str:
        raise FileNotFoundError(2, "No such file or directory", str(path))

    monkeypatch.setattr(jobs_mod, "_file_sha", gone)
    code = "import pathlib\npathlib.Path('dist').mkdir()\npathlib.Path('dist/a.zip').write_bytes(b'z')\n"
    m = JobManager()
    job = m.start("build", tmp_path, [PY, "-c", code])
    done = m.wait(job["id"], 15)
    assert done["status"] == "succeeded" and done["exit_code"] == 0, done
    (art,) = done["artifacts"]
    assert art["sha256"] is None and "No such file" in art["error"], art
    assert any("a.zip" in t and "No such file" in t for t in _texts(m, job["id"]))


def test_refusals(tmp_path: Path) -> None:
    m = JobManager()
    with pytest.raises(RpcError) as e:
        m.start("release", tmp_path)
    assert e.value.code == "INVALID_PARAMS"
    with pytest.raises(RpcError) as e:
        m.start("run", tmp_path / "missing", [PY])
    assert e.value.code == "NOT_FOUND"
    with pytest.raises(RpcError) as e:
        m.start("run", tmp_path, ["no-such-tool-xyz"])
    assert e.value.code == "NOT_FOUND"
    with pytest.raises(RpcError) as e:
        m.log("j999")
    assert e.value.code == "NOT_FOUND"
    job = m.start("run", tmp_path, [PY, "-c", "pass"])
    with pytest.raises(RpcError):
        m.log(job["id"], -1)
    m.wait(job["id"], 15)
