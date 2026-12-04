"""Shared fixtures for neutralino.updates unit tests (real files, real loopback servers)."""

from __future__ import annotations

import gzip
import io
import json
import tarfile
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from neutralino.updates import AppConfig, parse_config
from tests.support.release_server import FakeServer, sha256

APP_ID = "org.example.inventory"
PLATFORM = "linux-x86_64"


def make_tar(files: dict[str, bytes | None], *, links: dict[str, str] | None = None) -> bytes:
    """``None`` values are directories."""
    buf = io.BytesIO()
    # gzip mtime 0: the same files always give the same bytes (tests compare archives)
    with (
        gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz,
        tarfile.open(fileobj=gz, mode="w") as tar,
    ):
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            if data is None:
                info.type = tarfile.DIRTYPE
                info.mode = 0o755
                tar.addfile(info)
            else:
                info.size = len(data)
                info.mode = 0o755 if name.endswith((".py", ".sh")) else 0o644
                tar.addfile(info, io.BytesIO(data))
        for name, target in (links or {}).items():
            info = tarfile.TarInfo(name)
            info.type = tarfile.SYMTYPE
            info.linkname = target
            tar.addfile(info)
    return buf.getvalue()


def make_zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            info = zipfile.ZipInfo(name)
            info.filename = name  # as given: on Windows ZipInfo turns "a\\b" into "a/b"
            info.external_attr = (0o100644) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, data)
    return buf.getvalue()


def release_files(
    version: str, app_id: str = APP_ID, platform: str = PLATFORM
) -> dict[str, bytes | None]:
    info = {"applicationId": app_id, "version": version, "platform": platform, "entry": "app.py"}
    return {
        "boot.py": f"print('version {version}')\n".encode(),
        "release.json": json.dumps(info).encode(),
        "app/": None,
        "app/app.py": b"print('hello')\n",
    }


def release_archive(version: str, **kw: Any) -> bytes:
    return make_tar(release_files(version, **kw))


def manifest_doc(version: str, archive: bytes, *, name: str | None = None, url: str | None = None,
                 app_id: str = APP_ID, platform: str = PLATFORM, **asset: Any) -> dict[str, Any]:  # fmt: skip
    name = name or f"{app_id}-{version}-{platform}.tar.gz"
    entry = {"name": name, "url": url or name, "sha256": sha256(archive), "size": len(archive)}
    entry.update(asset)
    return {
        "schema_version": 1,
        "applicationId": app_id,
        "version": version,
        "assets": {platform: entry},
    }


def toml_text(doc: dict[str, Any]) -> str:
    """A TOML document for tables of scalars (test input only)."""
    out: list[str] = []
    for section, table in doc.items():
        out.append(f"[{section}]")
        for k, v in table.items():
            out.append(f"{k} = {json.dumps(v)}")
    return "\n".join(out) + "\n"


def cfg(doc: dict[str, Any]) -> AppConfig:
    return parse_config(toml_text(doc))


def config_for(url: str | None = None, *, version: str = "1.0.0", **updates: Any) -> AppConfig:
    doc: dict[str, Any] = {"app": {"id": APP_ID, "name": "Inventory", "version": version}}
    if url is not None:
        doc["updates"] = {"provider": "url", "url": url, **updates}
    elif updates:
        doc["updates"] = updates
    return cfg(doc)


def publish(server: FakeServer, version: str, archive: bytes | None = None, **kw: Any) -> str:
    archive = archive if archive is not None else release_archive(version)
    doc = manifest_doc(version, archive, **kw)
    name = doc["assets"][kw.get("platform", PLATFORM)]["name"]
    server.add(f"/rel/{name}", archive)
    server.add("/rel/manifest.json", doc)
    return f"{server.url}/rel/manifest.json"


def install_version(root: Path, version: str, *, boot: str | None = None) -> Path:
    d = root / "versions" / version
    (d / "app").mkdir(parents=True)
    (d / "boot.py").write_text(boot or f"print('version {version}')\n")
    (d / "release.json").write_text(json.dumps({"applicationId": APP_ID, "version": version}))
    return d


@pytest.fixture
def server() -> Iterator[FakeServer]:
    s = FakeServer("release")
    yield s
    s.close()
