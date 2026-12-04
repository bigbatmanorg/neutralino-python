"""Asset registration and content-addressed staging (fake renderer dir)."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from neutralino.errors import RuntimeIntegrityError, ValidationError
from neutralino.ui._assets import AppAssets, renderer_dir, renderer_manifest, stage  # pyright: ignore[reportPrivateUsage]


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_renderer(root: Path, files: dict[str, bytes] | None = None) -> dict[str, bytes]:
    files = files or {
        "index.html": b"<html></html>",
        "assets/app.js": b"console.log(1)",
        "assets/app.css": b"body{}",
    }
    root.mkdir(parents=True, exist_ok=True)
    for rel, data in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(data)
    manifest: dict[str, Any] = {"files": {r: sha(d) for r, d in files.items()}, "build": "b1"}
    (root / "manifest.json").write_text(json.dumps(manifest))
    return files


@pytest.fixture
def renderer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "renderer"
    write_renderer(root)
    monkeypatch.setenv("NEUTRALINO_UI_RENDERER_DIR", str(root))
    return root


def snapshot_tree(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


# -------------------------------------------------------------- AppAssets
def test_add_css_and_js_return_served_paths(tmp_path: Path) -> None:
    css, js = tmp_path / "a.css", tmp_path / "m.mjs"
    css.write_text("x")
    js.write_text("y")
    a = AppAssets()
    assert a.add_css(css) == "custom/css/a.css"
    assert a.add_js(js) == "custom/js/m.mjs"
    assert a.manifest() == {"css": ["custom/css/a.css"], "js": ["custom/js/m.mjs"]}


def test_add_css_wrong_suffix(tmp_path: Path) -> None:
    p = tmp_path / "a.txt"
    p.write_text("x")
    with pytest.raises(ValidationError, match=r"\.css"):
        AppAssets().add_css(p)


def test_add_js_wrong_suffix(tmp_path: Path) -> None:
    p = tmp_path / "a.ts"
    p.write_text("x")
    with pytest.raises(ValidationError, match=r"\.js"):
        AppAssets().add_js(p)


def test_add_rejects_missing_and_directories(tmp_path: Path) -> None:
    a = AppAssets()
    with pytest.raises(ValidationError):
        a.add_css(tmp_path / "missing.css")
    d = tmp_path / "d.css"
    d.mkdir()
    with pytest.raises(ValidationError, match="not a regular file"):
        a.add_css(d)
    with pytest.raises(ValidationError, match="not a regular file"):
        a.add_file(tmp_path)


def test_duplicate_basenames_get_unique_names(tmp_path: Path) -> None:
    (tmp_path / "x").mkdir()
    (tmp_path / "y").mkdir()
    for d in ("x", "y"):
        (tmp_path / d / "s.css").write_text(d)
    a = AppAssets()
    assert a.add_css(tmp_path / "x" / "s.css") == "custom/css/s.css"
    assert a.add_css(tmp_path / "y" / "s.css") == "custom/css/2-s.css"


def test_odd_filename_is_sanitised(tmp_path: Path) -> None:
    p = tmp_path / "we ird name!.css"
    p.write_text("x")
    assert AppAssets().add_css(p) == "custom/css/asset.css"


def test_add_file_default_and_explicit_names(tmp_path: Path) -> None:
    p = tmp_path / "logo.png"
    p.write_bytes(b"png")
    a = AppAssets()
    assert a.add_file(p) == "custom/files/logo.png"
    assert a.add_file(p, "img/l.png") == "custom/files/img/l.png"


@pytest.mark.parametrize(
    "name", ["../evil", "a/../../b", "/abs/path", "a b", "a/b c", "x" * 101, "a\\b", "a/;b"]
)
def test_add_file_rejects_unsafe_names(tmp_path: Path, name: str) -> None:
    p = tmp_path / "f.bin"
    p.write_bytes(b"x")
    with pytest.raises(ValidationError, match="invalid asset name"):
        AppAssets().add_file(p, name)
    assert not AppAssets().files


def test_add_file_resolves_symlink_to_regular_file(tmp_path: Path) -> None:
    real = tmp_path / "real.txt"
    real.write_text("x")
    link = tmp_path / "link.txt"
    link.symlink_to(real)
    a = AppAssets()
    a.add_file(link)
    assert a.files["real.txt"] == real.resolve()


def test_add_file_rejects_symlink_to_directory(tmp_path: Path) -> None:
    link = tmp_path / "dl"
    link.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValidationError, match="not a regular file"):
        AppAssets().add_file(link)


def test_add_dir_skips_symlinks_and_hidden(tmp_path: Path) -> None:
    root = tmp_path / "site"
    (root / "sub").mkdir(parents=True)
    (root / ".hidden").mkdir()
    (root / "a.txt").write_text("a")
    (root / "sub" / "b.txt").write_text("b")
    (root / ".secret").write_text("s")
    (root / ".hidden" / "c.txt").write_text("c")
    outside = tmp_path / "outside.txt"
    outside.write_text("o")
    (root / "link.txt").symlink_to(outside)
    (root / "dirlink").symlink_to(tmp_path, target_is_directory=True)
    a = AppAssets()
    out = a.add_dir(root)
    assert sorted(out) == ["custom/files/a.txt", "custom/files/sub/b.txt"]
    assert sorted(a.files) == ["a.txt", "sub/b.txt"]


def test_add_dir_with_prefix(tmp_path: Path) -> None:
    (tmp_path / "f.txt").write_text("x")
    a = AppAssets()
    assert a.add_dir(tmp_path, "pre") == ["custom/files/pre/f.txt"]


def test_add_dir_rejects_file_and_missing(tmp_path: Path) -> None:
    f = tmp_path / "f"
    f.write_text("x")
    with pytest.raises(ValidationError, match="not a directory"):
        AppAssets().add_dir(f)
    with pytest.raises(ValidationError, match="does not exist"):
        AppAssets().add_dir(tmp_path / "nope")


def test_digest_items_order_is_css_js_sorted_files(tmp_path: Path) -> None:
    for n in ("a.css", "b.js", "z.txt", "m.txt"):
        (tmp_path / n).write_text(n)
    a = AppAssets()
    a.add_file(tmp_path / "z.txt")
    a.add_file(tmp_path / "m.txt")
    a.add_js(tmp_path / "b.js")
    a.add_css(tmp_path / "a.css")
    assert [r for r, _ in a.digest_items()] == [
        "custom/css/a.css",
        "custom/js/b.js",
        "custom/files/m.txt",
        "custom/files/z.txt",
    ]


# ---------------------------------------------------- renderer discovery
def test_renderer_dir_honours_env(renderer: Path) -> None:
    assert renderer_dir() == renderer


def test_renderer_manifest_missing_is_integrity_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NEUTRALINO_UI_RENDERER_DIR", str(tmp_path))
    with pytest.raises(RuntimeIntegrityError, match="missing"):
        renderer_manifest()


@pytest.mark.parametrize("content", ['["x"]', '{"nofiles": 1}'])
def test_renderer_manifest_invalid(renderer: Path, content: str) -> None:
    (renderer / "manifest.json").write_text(content)
    with pytest.raises(RuntimeIntegrityError, match="invalid"):
        renderer_manifest()


# ------------------------------------------------------------------ stage
def test_stage_copies_renderer_and_marks_complete(renderer: Path, tmp_path: Path) -> None:
    dest = stage(AppAssets(), cache=tmp_path / "cache")
    assert (dest / ".complete").is_file()
    assert (dest / "index.html").read_bytes() == b"<html></html>"
    assert (dest / "assets" / "app.js").read_bytes() == b"console.log(1)"
    assert dest.parent == tmp_path / "cache" / "ui-stage"
    assert dest.name == (dest / ".complete").read_text()


@pytest.mark.skipif(
    not sys.platform.startswith("linux"),
    reason="POSIX modes under the Linux XDG cache layout; macOS uses ~/Library/Caches",
)
def test_stage_creates_private_cache_dirs_under_a_loose_umask(
    renderer: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P10 clean-room finding: under umask 002 the first UI start created the
    SDK cache root 0775, and the runtime lookup then refused it."""
    import stat

    from neutralino import runtime

    monkeypatch.delenv("NEUTRALINO_PYTHON_CACHE", raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    old = os.umask(0o002)
    try:
        dest = stage(AppAssets())
    finally:
        os.umask(old)
    root = tmp_path / "xdg" / "neutralino-python"
    for d in (root, root / "ui-stage"):
        assert not stat.S_IMODE(d.stat().st_mode) & (stat.S_IWGRP | stat.S_IWOTH), d
    assert dest.parent == root / "ui-stage"
    runtime._ensure_chain("6.11.0", "linux-x86_64")  # pyright: ignore[reportPrivateUsage]


def test_stage_is_content_addressed_same_inputs_same_dir(renderer: Path, tmp_path: Path) -> None:
    cache = tmp_path / "c"
    d1 = stage(AppAssets(), cache=cache)
    d2 = stage(AppAssets(), cache=cache)
    assert d1 == d2
    assert len([p for p in (cache / "ui-stage").iterdir() if not p.name.startswith(".")]) == 1


def test_stage_changed_custom_file_gives_new_dir(renderer: Path, tmp_path: Path) -> None:
    css = tmp_path / "s.css"
    css.write_text("a{}")
    a = AppAssets()
    a.add_css(css)
    d1 = stage(a, cache=tmp_path / "c")
    css.write_text("b{}")
    d2 = stage(a, cache=tmp_path / "c")
    assert d1 != d2
    assert (d1 / "custom/css/s.css").read_text() == "a{}"
    assert (d2 / "custom/css/s.css").read_text() == "b{}"


def test_stage_includes_files_and_extra(renderer: Path, tmp_path: Path) -> None:
    f = tmp_path / "logo.bin"
    f.write_bytes(b"\x00\x01")
    a = AppAssets()
    a.add_file(f)
    dest = stage(a, {"ui-app.json": b"{}"}, cache=tmp_path / "c")
    assert (dest / "custom/files/logo.bin").read_bytes() == b"\x00\x01"
    assert (dest / "ui-app.json").read_bytes() == b"{}"


def test_stage_extra_changes_digest(renderer: Path, tmp_path: Path) -> None:
    d1 = stage(AppAssets(), {"x.json": b"1"}, cache=tmp_path / "c")
    d2 = stage(AppAssets(), {"x.json": b"2"}, cache=tmp_path / "c")
    assert d1 != d2


def test_stage_changed_manifest_changes_digest(renderer: Path, tmp_path: Path) -> None:
    d1 = stage(AppAssets(), cache=tmp_path / "c")
    files = write_renderer(renderer, {"index.html": b"new"})
    assert files
    d2 = stage(AppAssets(), cache=tmp_path / "c")
    assert d1 != d2


def test_stage_never_writes_into_renderer_dir(renderer: Path, tmp_path: Path) -> None:
    before = snapshot_tree(renderer)
    mtimes = {p: p.stat().st_mtime_ns for p in renderer.rglob("*")}
    stage(AppAssets(), {"e.json": b"{}"}, cache=tmp_path / "c")
    assert snapshot_tree(renderer) == before
    assert {p: p.stat().st_mtime_ns for p in renderer.rglob("*")} == mtimes
    assert not (tmp_path / "c").samefile(renderer)


def test_stage_tampered_renderer_file_raises_and_leaves_no_stage(
    renderer: Path, tmp_path: Path
) -> None:
    (renderer / "assets" / "app.js").write_bytes(b"evil()")
    cache = tmp_path / "c"
    with pytest.raises(RuntimeIntegrityError, match="missing or modified"):
        stage(AppAssets(), cache=cache)
    # only the lock bookkeeping (.lock, .inuse) remains, no stage or temp dir
    leftovers = [p.name for p in (cache / "ui-stage").iterdir()]
    assert sorted(leftovers) == [".inuse", ".lock"]


def test_stage_missing_renderer_file_raises(renderer: Path, tmp_path: Path) -> None:
    (renderer / "index.html").unlink()
    with pytest.raises(RuntimeIntegrityError, match="missing or modified"):
        stage(AppAssets(), cache=tmp_path / "c")


@pytest.mark.parametrize("rel", ["../escape.txt", "/etc/passwd", "a/../../b"])
def test_stage_unsafe_manifest_path_raises(renderer: Path, tmp_path: Path, rel: str) -> None:
    mf = json.loads((renderer / "manifest.json").read_text())
    mf["files"][rel] = sha(b"x")
    (renderer / "manifest.json").write_text(json.dumps(mf))
    cache = tmp_path / "c"
    with pytest.raises(RuntimeIntegrityError, match="unsafe path"):
        stage(AppAssets(), cache=cache)
    assert not (tmp_path / "escape.txt").exists()
    assert not (cache / "ui-stage").exists()  # refused before anything is created


def test_stage_reuse_skips_verification_of_complete_stage(renderer: Path, tmp_path: Path) -> None:
    cache = tmp_path / "c"
    d1 = stage(AppAssets(), cache=cache)
    # source tampered after staging: the manifest (the digest input) is unchanged
    (renderer / "assets" / "app.js").write_bytes(b"evil()")
    d2 = stage(AppAssets(), cache=cache)
    assert d1 == d2
    assert (d2 / "assets" / "app.js").read_bytes() == b"console.log(1)"


def test_incomplete_stage_dir_is_not_reused(renderer: Path, tmp_path: Path) -> None:
    cache = tmp_path / "c"
    d1 = stage(AppAssets(), cache=cache)
    (d1 / ".complete").unlink()
    os.rename(d1, d1.with_name(d1.name + "-old"))
    d2 = stage(AppAssets(), cache=cache)
    assert d2 == d1 and (d2 / ".complete").is_file()


def test_stage_prunes_leftover_old_tmp_dirs(renderer: Path, tmp_path: Path) -> None:
    cache = tmp_path / "c"
    root = cache / "ui-stage"
    root.mkdir(parents=True)
    old = root / ".tmp-dead-1234"
    old.mkdir()
    os.utime(old, (1, 1))
    fresh = root / ".tmp-live-5678"
    fresh.mkdir()
    stage(AppAssets(), cache=cache)
    assert not old.exists() and fresh.exists()


# ------------------------------------------- self-healing stages (remediation R4)
def test_cached_stage_with_a_damaged_file_is_rebuilt(renderer: Path, tmp_path: Path) -> None:
    cache = tmp_path / "c"
    d1 = stage(AppAssets(), cache=cache)
    (d1 / "assets" / "app.js").write_bytes(b"damaged")
    d2 = stage(AppAssets(), cache=cache)
    assert d2 == d1
    assert (d2 / "assets" / "app.js").read_bytes() == b"console.log(1)"
    assert not [p for p in (cache / "ui-stage").iterdir() if p.name.startswith(".old-")]


def test_cached_stage_with_a_missing_file_is_rebuilt(renderer: Path, tmp_path: Path) -> None:
    cache = tmp_path / "c"
    custom = tmp_path / "x.css"
    custom.write_text("a{}")
    a = AppAssets()
    a.add_css(custom)
    d1 = stage(a, {"ui-app.json": b"{}"}, cache=cache)
    for rel in ("index.html", "custom/css/x.css", "ui-app.json"):
        (d1 / rel).unlink()
    d2 = stage(a, {"ui-app.json": b"{}"}, cache=cache)
    assert d2 == d1
    assert (d2 / "index.html").read_bytes() == b"<html></html>"
    assert (d2 / "custom" / "css" / "x.css").read_text() == "a{}"
    assert (d2 / "ui-app.json").read_bytes() == b"{}"


def test_prune_keeps_a_stage_a_running_app_uses(renderer: Path, tmp_path: Path) -> None:
    import subprocess
    import sys
    import textwrap

    cache = tmp_path / "c"
    # A separate process stages and keeps running (like an application).
    holder = textwrap.dedent(
        f"""
        import sys
        from pathlib import Path
        from neutralino.ui._assets import AppAssets, stage
        d = stage(AppAssets(), {{"held.json": sys.argv[1].encode()}}, cache=Path({str(cache)!r}))
        print(d, flush=True)
        if sys.argv[2] == "wait":
            sys.stdin.read()
        """
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", holder, "1", "wait"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stdout is not None
        held = Path(proc.stdout.readline().strip())
        # A process that staged and exited does not protect its stage.
        out = subprocess.run(
            [sys.executable, "-c", holder, "2", "exit"], check=True, capture_output=True, text=True
        )
        exited = Path(out.stdout.strip())
        for i in range(10):
            stage(AppAssets(), {"n.json": str(i).encode()}, cache=cache)
        for p in (cache / "ui-stage").iterdir():
            if (p / ".complete").is_file():  # all stale; the two process stages oldest
                os.utime(p / ".complete", (1, 1) if p in (held, exited) else (2, 2))
        stage(AppAssets(), {"n.json": b"last"}, cache=cache)
        assert (held / "held.json").read_bytes() == b"1"
        assert (held / ".complete").is_file()
        assert not exited.exists()
    finally:
        assert proc.stdin is not None
        proc.stdin.close()
        proc.wait(timeout=30)


def test_in_use_lock_files_of_exited_processes_are_swept(renderer: Path, tmp_path: Path) -> None:
    import subprocess
    import sys

    cache = tmp_path / "c"
    code = (
        "from pathlib import Path; from neutralino.ui._assets import AppAssets, stage; "
        f"stage(AppAssets(), cache=Path({str(cache)!r}))"
    )
    for _ in range(3):
        subprocess.run([sys.executable, "-c", code], check=True)
    dest = stage(AppAssets(), cache=cache)
    locks = sorted(p.name for p in (cache / "ui-stage" / ".inuse").iterdir())
    assert locks == [f"{dest.name}-{os.getpid()}"]  # only this live process's lock remains


def test_a_build_that_lost_the_race_keeps_the_complete_stage(
    renderer: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Audit R1.12 #1: process B saw "not built", process A then published the
    stage; B's finished build must not swap out A's complete (in-use) tree."""
    from neutralino.ui import _assets

    cache = tmp_path / "c"
    first = stage(AppAssets(), cache=cache)
    inode = first.stat().st_ino
    real = _assets._stage_ok
    calls = {"n": 0}

    def stale_first_check(dest: Path, expected: dict[str, str]) -> bool:
        calls["n"] += 1
        return False if calls["n"] == 1 else real(dest, expected)

    monkeypatch.setattr(_assets, "_stage_ok", stale_first_check)
    again = stage(AppAssets(), cache=cache)
    assert again == first and again.stat().st_ino == inode
    assert not [p for p in (cache / "ui-stage").iterdir() if p.name.startswith(".tmp-")]
