"""SemVer parsing/precedence, app.toml loading and manifest schema (P07.04)."""

from __future__ import annotations

import itertools
import json
from pathlib import Path

import pytest

from neutralino.updates import (
    ConfigError,
    InvalidManifestError,
    WrongApplicationError,
    WrongPlatformError,
    current_platform,
    is_newer,
    load_config,
    parse_manifest,
    parse_version,
)
from tests.unit.updates.conftest import APP_ID, cfg, manifest_doc, release_archive

# ------------------------------------------------------------------ semver


@pytest.mark.parametrize(
    "text",
    ["0.0.0", "1.2.3", "10.20.30", "1.0.0-alpha", "1.0.0-alpha.1", "1.0.0-0.3.7",
     "1.0.0-x.7.z.92", "1.0.0+20130313144700", "1.0.0-beta+exp.sha.5114f85", "1.0.0-x-y-z.--"],
)  # fmt: skip
def test_valid_versions_roundtrip(text: str) -> None:
    assert str(parse_version(text)) == text


@pytest.mark.parametrize(
    "text",
    ["", "1", "1.2", "v1.2.3", "01.2.3", "1.02.3", "1.2.03", "1.2.3-", "1.2.3-01", "1.2.3+",
     "1.2.3-a..b", "1.2.3/../../x", "../1.2.3", "1.2.3\n", " 1.2.3", "1.2.3-ü", "1.2.3-" + "a" * 200,
     "99999999999999999999.0.0"],
)  # fmt: skip
def test_malformed_versions_rejected(text: str) -> None:
    with pytest.raises(ValueError):
        parse_version(text)


def test_precedence_follows_semver_11() -> None:
    chain = ["1.0.0-alpha", "1.0.0-alpha.1", "1.0.0-alpha.beta", "1.0.0-beta", "1.0.0-beta.2",
             "1.0.0-beta.11", "1.0.0-rc.1", "1.0.0", "1.0.1", "1.1.0", "2.0.0"]  # fmt: skip
    parsed = [parse_version(v) for v in chain]
    assert parsed == sorted(reversed(parsed))
    assert all(a < b for a, b in itertools.pairwise(parsed))


def test_build_metadata_ignored_for_precedence() -> None:
    assert parse_version("1.0.0+a") == parse_version("1.0.0+b")
    assert not is_newer("1.0.0+zzz", "1.0.0")
    assert is_newer("1.0.1", "1.0.0+zzz")
    assert not is_newer("0.9.9", "1.0.0")
    assert parse_version("1.0.0-rc.1").is_prerelease


# ------------------------------------------------------------------ config

FULL = """
[app]
id = "org.example.inventory"
name = "Inventory"
version = "1.2.0"
entry = "app.py"

[updates]
enabled = true
provider = "github"
repository = "owner/name"
auth = "auto"
channel = "stable"
check_on_startup = true
check_interval_hours = 24
silent_on_failure = true
activation = "next-start"
keep_versions = 2

[package]
requirements = "requirements.txt"
python = ">=3.11"
"""


def write(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "app.toml"
    p.write_text(text, encoding="utf-8")
    return p


def test_schema_example_loads(tmp_path: Path) -> None:
    c = load_config(write(tmp_path, FULL))
    assert c.app.id == APP_ID and c.app.version == "1.2.0" and c.app.entry == "app.py"
    u = c.updates
    assert u.enabled and u.provider == "github" and u.repository == "owner/name"
    assert (u.auth, u.channel, u.activation, u.keep_versions) == ("auto", "stable", "next-start", 2)
    assert u.check_interval_hours == 24.0 and u.silent_on_failure and u.check_on_startup
    assert c.package is not None and c.package.requirements == "requirements.txt"
    assert c.path == (tmp_path / "app.toml").resolve()


def test_updates_absent_means_disabled(tmp_path: Path) -> None:
    c = load_config(write(tmp_path, '[app]\nid="a.b"\nname="A"\nversion="0.1.0"\n'))
    assert not c.updates.enabled and c.package is None


def test_url_provider_loopback_http_only() -> None:
    base = {"app": {"id": "a.b", "name": "A", "version": "1.0.0"}}
    ok = cfg({**base, "updates": {"provider": "url", "url": "http://127.0.0.1:8765/m.json"}})
    assert ok.updates.url == "http://127.0.0.1:8765/m.json" and ok.updates.repository is None
    cfg({**base, "updates": {"provider": "url", "url": "https://example.org/m.json"}})
    with pytest.raises(ConfigError, match="https required"):
        cfg({**base, "updates": {"provider": "url", "url": "http://example.org/m.json"}})


@pytest.mark.parametrize(
    ("updates", "match"),
    [
        ({"repository": "owner/name", "colour": "red"}, "unknown key"),
        ({"repository": "owner"}, "owner/name"),
        ({"repository": "own er/name"}, "owner/name"),
        ({"repository": "owner/.."}, "owner/name"),
        ({"repository": "o/n", "url": "https://x/m.json"}, "only valid"),
        ({"provider": "url", "repository": "o/n", "url": "https://x/m"}, "only valid"),
        ({"provider": "gitlab", "repository": "o/n"}, "provider"),
        ({"repository": "o/n", "auth": "token"}, "auth"),
        ({"repository": "o/n", "channel": "nightly"}, "channel"),
        ({"repository": "o/n", "activation": "now"}, "activation"),
        ({"repository": "o/n", "enabled": 1}, "enabled has the wrong type"),
        ({"repository": "o/n", "check_interval_hours": True}, "check_interval_hours"),
        ({"repository": "o/n", "check_interval_hours": -1}, "check_interval_hours"),
        ({"repository": "o/n", "keep_versions": 0}, "keep_versions"),
        ({"repository": "o/n", "keep_versions": 2.0}, "keep_versions"),
        ({"provider": "url", "url": "file:///etc/passwd"}, "url"),
        ({"provider": "url", "url": "ftp://host/m.json"}, "https required"),
        ({"provider": "url", "url": "https://user:pw@host/m.json"}, "credentials"),
    ],
)
def test_invalid_updates_rejected(updates: dict[str, object], match: str) -> None:
    with pytest.raises(ConfigError, match=match):
        cfg({"app": {"id": "a.b", "name": "A", "version": "1.0.0"}, "updates": updates})


@pytest.mark.parametrize(
    ("app", "match"),
    [
        ({"name": "A", "version": "1.0.0"}, r"\[app\]\.id \(a string\) is required"),
        ({"id": "../x", "name": "A", "version": "1.0.0"}, "use letters, digits"),
        ({"id": "a.b", "name": "A", "version": "v1.0.0"}, "version"),
        ({"id": "a.b", "name": "A", "version": "1.0.0", "entry": "../app.py"}, "relative path"),
        ({"id": "a.b", "name": "A", "version": "1.0.0", "entry": "/abs.py"}, "relative path"),
        ({"id": "a.b", "name": "A", "version": "1.0.0", "entry": "C:\\x.py"}, "relative path"),
        ({"id": "a.b", "name": "", "version": "1.0.0"}, "1-200 characters"),
        ({"id": "a.b", "name": "A", "version": "1.0.0", "extra": 1}, "unknown key"),
    ],
)
def test_invalid_app_rejected(app: dict[str, object], match: str) -> None:
    with pytest.raises(ConfigError, match=match):
        cfg({"app": app})


def test_unknown_section_and_file_errors(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="unknown section"):
        cfg({"app": {"id": "a.b", "name": "A", "version": "1.0.0"}, "build": {"x": 1}})
    with pytest.raises(ConfigError, match=r"\[app\] section is required"):
        cfg({})
    with pytest.raises(ConfigError, match="cannot read"):
        load_config(tmp_path / "missing.toml")
    with pytest.raises(ConfigError, match=r"Expected .\]. at the end"):
        load_config(write(tmp_path, "[app\n"))
    (tmp_path / "app.toml").write_bytes(b"\xff\xfe")
    with pytest.raises(ConfigError, match="UTF-8"):
        load_config(tmp_path / "app.toml")
    (tmp_path / "app.toml").write_bytes(b"#" * (300 * 1024))
    with pytest.raises(ConfigError, match="larger"):
        load_config(tmp_path / "app.toml")


# ---------------------------------------------------------------- manifest


def test_manifest_valid_and_roundtrip() -> None:
    doc = manifest_doc("1.1.0", release_archive("1.1.0"))
    m = parse_manifest(json.dumps(doc), application_id=APP_ID)
    assert m.version == "1.1.0" and m.application_id == APP_ID
    a = m.asset_for("linux-x86_64")
    assert a.name.endswith(".tar.gz") and a.archive_format == "tar.gz" and a.size > 0
    assert parse_manifest(m.to_json()) == m
    with pytest.raises(WrongPlatformError, match="no build for windows-x86_64"):
        m.asset_for("windows-x86_64")


def test_manifest_wrong_application() -> None:
    doc = manifest_doc("1.1.0", b"x", app_id="org.other.app")
    with pytest.raises(WrongApplicationError):
        parse_manifest(doc, application_id=APP_ID)


@pytest.mark.parametrize(
    ("mutate", "match"),
    [
        (lambda d: d.update(schema_version=2), "schema_version"),
        (lambda d: d.update(schema_version=True), "schema_version"),
        (lambda d: d.update(version="1.1"), "SemVer"),
        (lambda d: d.update(version="../1.1.0"), "SemVer"),
        (lambda d: d.pop("applicationId"), "applicationId"),
        (lambda d: d.update(assets={}), "assets"),
        (lambda d: d["assets"]["linux-x86_64"].update(sha256="ABC"), "sha256"),
        (lambda d: d["assets"]["linux-x86_64"].update(sha256="A" * 64), "sha256"),
        (lambda d: d["assets"]["linux-x86_64"].update(size=0), "size"),
        (lambda d: d["assets"]["linux-x86_64"].update(size=True), "size"),
        (lambda d: d["assets"]["linux-x86_64"].update(size=1 << 40), "size"),
        (lambda d: d["assets"]["linux-x86_64"].update(name="../evil.tar.gz"), "unsafe name"),
        (lambda d: d["assets"]["linux-x86_64"].update(name=".hidden.tar.gz"), "unsafe name"),
        (lambda d: d["assets"]["linux-x86_64"].update(name="app.exe"), "archive"),
        (lambda d: d["assets"]["linux-x86_64"].pop("url"), "url"),
    ],
)
def test_manifest_schema_violations(mutate, match: str) -> None:
    doc = manifest_doc("1.1.0", b"archive")
    mutate(doc)
    with pytest.raises(InvalidManifestError, match=match):
        parse_manifest(doc, application_id=APP_ID)


def test_manifest_not_json_or_too_large() -> None:
    with pytest.raises(InvalidManifestError, match="JSON"):
        parse_manifest(b"{nope")
    with pytest.raises(InvalidManifestError, match="larger"):
        parse_manifest(b" " * (300 * 1024))
    with pytest.raises(InvalidManifestError, match="object"):
        parse_manifest(b"[]")


def test_legacy_pmo_manifest_still_read() -> None:
    legacy = {
        "applicationId": APP_ID,
        "version": "0.0.2",
        "assets": {"linux_x64": {"url": "https://example.org/d/pmo-0.0.2-linux_x64.tar.gz",
                                 "sha256": "a" * 64, "size": 10}},
    }  # fmt: skip
    m = parse_manifest(legacy, application_id=APP_ID)
    assert m.asset_for("linux-x86_64").name == "pmo-0.0.2-linux_x64.tar.gz"


def test_unknown_platforms_ignored_and_mapping() -> None:
    doc = manifest_doc("1.0.0", b"x")
    doc["assets"]["plan9-mips"] = {"bogus": True}
    assert set(parse_manifest(doc).assets) == {"linux-x86_64"}
    assert current_platform("linux", "x86_64") == "linux-x86_64"
    assert current_platform("linux", "AMD64") == "linux-x86_64"
    assert current_platform("win32", "AMD64") == "windows-x86_64"
    assert current_platform("darwin", "arm64") == "macos-arm64"
    assert current_platform("darwin", "x86_64") == "macos-x86_64"
    with pytest.raises(WrongPlatformError):
        current_platform("linux", "riscv64")


# ------------------------------------------- UPD-005 (remediation R1.11)
def test_github_url_defaults_to_github_com_and_derives_the_api() -> None:
    from neutralino.updates.config import github_api_base

    base = {"app": {"id": "a.b", "name": "A", "version": "1.0.0"}}
    c = cfg({**base, "updates": {"repository": "o/n"}})
    assert c.updates.github_url == "https://github.com"
    assert github_api_base(c.updates.github_url) == "https://api.github.com"
    ghe = cfg({**base, "updates": {"repository": "o/n", "github_url": "https://ghe.example.test/"}})
    assert ghe.updates.github_url == "https://ghe.example.test"
    assert github_api_base(ghe.updates.github_url) == "https://ghe.example.test/api/v3"
    fake = cfg({**base, "updates": {"repository": "o/n", "github_url": "http://127.0.0.1:8123"}})
    assert github_api_base(fake.updates.github_url) == "http://127.0.0.1:8123/api/v3"
    # audit R1.12 #3: case and the default port do not make github.com an Enterprise host
    for spelling in ("https://GitHub.com", "HTTPS://github.com:443/", "https://github.COM"):
        c = cfg({**base, "updates": {"repository": "o/n", "github_url": spelling}})
        assert c.updates.github_url == "https://github.com"
        assert github_api_base(c.updates.github_url) == "https://api.github.com"
    ghe = cfg(
        {**base, "updates": {"repository": "o/n", "github_url": "https://GHE.example.test:8443"}}
    )
    assert ghe.updates.github_url == "https://ghe.example.test:8443"


@pytest.mark.parametrize(
    ("updates", "match"),
    [
        ({"repository": "o/n", "github_url": "http://ghe.example.test"}, "https required"),
        ({"repository": "o/n", "github_url": "https://ghe.example.test/x?y=1"}, "github_url"),
        ({"repository": "o/n", "github_url": 5}, "github_url"),
        (
            {"provider": "url", "url": "https://x/m.json", "github_url": "https://g.test"},
            "only valid",
        ),
    ],
)
def test_invalid_github_url_rejected(updates: dict[str, object], match: str) -> None:
    with pytest.raises(ConfigError, match=match):
        cfg({"app": {"id": "a.b", "name": "A", "version": "1.0.0"}, "updates": updates})


def test_manager_and_installer_use_the_configured_github_host(tmp_path: Path) -> None:
    from neutralino.updates import InstallPaths, UpdateManager
    from neutralino.updates.release import render_installer
    from neutralino.updates.sources import GitHubSource

    base = {"app": {"id": "a.b", "name": "A", "version": "1.0.0"}}
    default = cfg({**base, "updates": {"repository": "o/n"}})
    src = UpdateManager(default, InstallPaths(tmp_path / "d"), env={}).source
    assert isinstance(src, GitHubSource) and src.api == "https://api.github.com"
    text = render_installer(default)
    assert "GITHUB_URL=https://github.com" in text
    ghe = cfg({**base, "updates": {"repository": "o/n", "github_url": "https://ghe.example.test"}})
    src = UpdateManager(ghe, InstallPaths(tmp_path / "g"), env={}).source
    assert isinstance(src, GitHubSource) and src.api == "https://ghe.example.test/api/v3"
    text = render_installer(ghe)
    assert "GITHUB_URL=https://ghe.example.test" in text
    assert 'BASE="$GITHUB_URL/$REPO/releases' in text
    assert "github.com/$REPO" not in text  # no hard-coded host left in the download paths
