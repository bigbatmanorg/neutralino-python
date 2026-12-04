"""Unit tests for the native codec and credential parsing (P01)."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from neutralino import protocol
from neutralino.errors import CredentialsError, NativeError, ProtocolError, ValidationError
from neutralino.protocol import NativeEvent, NativeResponse
from neutralino.types import UNSET, Credentials

FIXTURES = Path(__file__).resolve().parents[2] / "contracts" / "fixtures" / "native"


def captured(name: str) -> dict:
    return json.loads((FIXTURES / "captures.json").read_text())[name]["message"]


class TestEncode:
    def test_shape_and_omitted_data(self) -> None:
        frame = json.loads(protocol.encode_request("id1", "computer.getArch", "tok"))
        assert frame == {"id": "id1", "method": "computer.getArch", "accessToken": "tok"}

    def test_null_and_falsy_values_preserved(self) -> None:
        data = {"a": None, "b": False, "c": 0, "d": "", "e": [], "f": {}}
        frame = json.loads(protocol.encode_request("i", "x.y", "t", data))
        assert frame["data"] == data

    def test_unicode_and_nul_are_utf8_not_escaped(self) -> None:
        text = protocol.encode_request("i", "x.y", "t", {"s": "žluť\u0000✓😀"})
        assert "žluť" in text and "\\u0000" in text
        assert json.loads(text)["data"]["s"] == "žluť\u0000✓😀"

    @pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
    def test_rejects_non_finite(self, bad: float) -> None:
        with pytest.raises(ValidationError):
            protocol.encode_request("i", "x.y", "t", {"v": bad})

    def test_rejects_non_json_objects(self) -> None:
        with pytest.raises(ValidationError):
            protocol.encode_request("i", "x.y", "t", {"v": object()})
        with pytest.raises(ValidationError):
            protocol.encode_request("i", "x.y", "t", {"v": b"bytes"})
        with pytest.raises(ValidationError):
            protocol.encode_request("i", "x.y", "t", {1: "non-string key"})

    def test_depth_limit(self) -> None:
        deep: object = "x"
        for _ in range(70):
            deep = [deep]
        with pytest.raises(ValidationError, match="nesting"):
            protocol.encode_request("i", "x.y", "t", deep, max_depth=64)

    def test_size_limit_before_send(self) -> None:
        with pytest.raises(ValidationError, match="message limit"):
            protocol.encode_request("i", "x.y", "t", {"s": "a" * 2000}, max_bytes=1000)

    def test_integer_ranges(self) -> None:
        protocol.check_json(2**63 - 1, max_depth=4)
        with pytest.raises(ValidationError):
            protocol.check_json(2**64, max_depth=4)
        with pytest.raises(ValidationError):
            protocol.check_json(2**53, max_depth=4, safe_integers=True)

    @pytest.mark.parametrize("method", ["", "noDot", "a.b.c", "1x.y", "x.y z", "../x"])
    def test_invalid_method_names(self, method: str) -> None:
        with pytest.raises(ValidationError):
            protocol.encode_request("i", method, "t")

    def test_tuples_and_mappings_serialise(self) -> None:
        frame = json.loads(protocol.encode_request("i", "x.y", "t", {"p": ("a", "b")}))
        assert frame["data"] == {"p": ["a", "b"]}


class TestDecode:
    def test_captured_success_value(self) -> None:
        r = protocol.decode_frame(json.dumps(captured("success_string")))
        assert isinstance(r, NativeResponse)
        assert protocol.decode_result(r) == "x64"

    def test_captured_void_returns_none(self) -> None:
        r = protocol.decode_frame(json.dumps(captured("success_void_window")))
        assert protocol.decode_result(r) is None

    def test_captured_message_void(self) -> None:
        r = protocol.decode_frame(json.dumps(captured("success_message_void")))
        assert protocol.decode_result(r) is None

    def test_captured_null_value(self) -> None:
        r = protocol.decode_frame(json.dumps(captured("success_null_clipboard_image")))
        assert protocol.decode_result(r) is None

    @pytest.mark.parametrize("value", [False, 0, "", [], {}])
    def test_falsy_values_preserved(self, value: object) -> None:
        r = NativeResponse("i", "m.x", {"success": True, "returnValue": value})
        assert protocol.decode_result(r) == value
        assert type(protocol.decode_result(r)) is type(value)

    @pytest.mark.parametrize(
        "name,code",
        [
            ("error_storage_missing_key", "NE_ST_NOSTKEX"),
            ("error_unknown_method", "NE_RT_NATNTIM"),
            ("error_invalid_token", "NE_RT_INVTOKN"),
            ("error_missing_required_arg", "NE_RT_NATRTER"),
            ("error_dispatch_not_connected", "NE_EX_EXTNOTC"),
        ],
    )
    def test_captured_errors(self, name: str, code: str) -> None:
        msg = captured(name)
        r = protocol.decode_frame(json.dumps(msg))
        with pytest.raises(NativeError) as ei:
            protocol.decode_result(r)
        assert ei.value.code == code
        assert ei.value.message == msg["data"]["error"]["message"]
        assert ei.value.method == msg["method"]

    def test_error_wins_over_return_value(self) -> None:
        r = NativeResponse(
            "i",
            "filesystem.readDirectory",
            {"returnValue": [], "error": {"code": "NE_FS_SCOPERR", "message": "x"}},
        )
        with pytest.raises(NativeError):
            protocol.decode_result(r)

    def test_error_extra_fields_kept_as_details(self) -> None:
        r = NativeResponse("i", "m.x", {"error": {"code": "C", "message": "m", "extra": 1}})
        with pytest.raises(NativeError) as ei:
            protocol.decode_result(r)
        assert ei.value.details == {"extra": 1}

    @pytest.mark.parametrize("data", [None, {}, {"success": False}, [], "x"])
    def test_unrecognised_payload_is_protocol_error(self, data: object) -> None:
        with pytest.raises(ProtocolError):
            protocol.decode_result(NativeResponse("i", "m.x", data))

    def test_events(self) -> None:
        for ev in json.loads((FIXTURES / "events_broadcast.json").read_text()):
            f = protocol.decode_frame(json.dumps(ev))
            assert isinstance(f, NativeEvent)
            assert f.event == ev["event"]

    @pytest.mark.parametrize(
        "raw", ["{bad", "[]", "1", '{"id": 5}', '{"event": 3}', '{"neither": 1}']
    )
    def test_invalid_frames(self, raw: str) -> None:
        with pytest.raises(ProtocolError):
            protocol.decode_frame(raw)


class TestCredentials:
    def test_auth_file_fixture_shape(self) -> None:
        fx = json.loads((FIXTURES / "auth_info.json").read_text())
        assert sorted(fx) == ["nlConnectToken", "nlPort", "nlToken"]
        raw = json.dumps({"nlToken": "abc.def", "nlConnectToken": "def", "nlPort": 40000})
        c = protocol.parse_auth_file(raw, "org.x.y")
        assert c == Credentials(40000, "abc.def", "def", "org.x.y")

    def test_stdin_fixture_shape_with_string_port(self) -> None:
        fx = json.loads((FIXTURES / "stdin_bootstrap.json").read_text())
        assert sorted(fx) == ["nlConnectToken", "nlExtensionId", "nlPort", "nlToken"]
        raw = json.dumps(
            {"nlPort": "41234", "nlToken": "a.b", "nlConnectToken": "b", "nlExtensionId": "org.ext"}
        )
        c = protocol.parse_stdin_bootstrap(raw)
        assert c.port == 41234 and c.extension_id == "org.ext"

    def test_numeric_port_accepted_on_stdin(self) -> None:
        raw = json.dumps(
            {"nlPort": 41234, "nlToken": "a.b", "nlConnectToken": "b", "nlExtensionId": "org.ext"}
        )
        assert protocol.parse_stdin_bootstrap(raw).port == 41234

    @pytest.mark.parametrize(
        "obj",
        [
            {"nlToken": "a", "nlConnectToken": "b"},
            {"nlPort": 0, "nlToken": "a", "nlConnectToken": "b"},
            {"nlPort": 70000, "nlToken": "a", "nlConnectToken": "b"},
            {"nlPort": "12a", "nlToken": "a", "nlConnectToken": "b"},
            {"nlPort": True, "nlToken": "a", "nlConnectToken": "b"},
            {"nlPort": 1.5, "nlToken": "a", "nlConnectToken": "b"},
            {"nlPort": 1, "nlToken": "", "nlConnectToken": "b"},
            {"nlPort": 1, "nlToken": "a", "nlConnectToken": None},
            {"nlPort": 1, "nlToken": "a b", "nlConnectToken": "b"},
            {"nlPort": 1, "nlToken": "a", "nlConnectToken": "b&x=1"},
        ],
    )
    def test_auth_file_rejects(self, obj: dict) -> None:
        with pytest.raises(CredentialsError):
            protocol.parse_auth_file(json.dumps(obj))

    @pytest.mark.parametrize(
        "raw",
        [
            b"",
            b"{",
            b'{"nlPort":1,"nlToken":"a","nlConnectToken":"b"} trailing',
            b"[1]",
            b"\xff\xfe",
            b" " * (70 * 1024),
        ],
    )
    def test_malformed_documents(self, raw: bytes) -> None:
        with pytest.raises(CredentialsError):
            protocol.parse_auth_file(raw)

    def test_stdin_requires_valid_extension_id(self) -> None:
        base = {"nlPort": 1, "nlToken": "a", "nlConnectToken": "b"}
        for ext in [None, "", "bad id", "x" * 200, "a/b"]:
            with pytest.raises(CredentialsError):
                protocol.parse_stdin_bootstrap(json.dumps({**base, "nlExtensionId": ext}))

    def test_secrets_not_in_repr_or_str(self) -> None:
        c = Credentials(1234, "SECRET.TOKEN", "TOKEN", "org.x")
        assert "SECRET" not in repr(c) and "TOKEN" not in repr(c)
        assert "SECRET" not in str(c) and "TOKEN" not in str(c)

    def test_errors_never_echo_secrets(self) -> None:
        raw = json.dumps({"nlPort": 99999, "nlToken": "SECRETVALUE", "nlConnectToken": "X"})
        with pytest.raises(CredentialsError) as ei:
            protocol.parse_auth_file(raw)
        assert "SECRETVALUE" not in str(ei.value)

    def test_connect_url_is_local_only(self) -> None:
        c = Credentials(1234, "a.b", "b")
        assert protocol.build_connect_url(c, "org.x") == (
            "ws://127.0.0.1:1234?extensionId=org.x&connectToken=b"
        )
        with pytest.raises(ValidationError):
            protocol.build_connect_url(c, "org.x", host="10.0.0.1")
        with pytest.raises(CredentialsError):
            protocol.build_connect_url(c, "bad id")


def test_unset_is_falsy_singleton() -> None:
    assert not UNSET
    assert repr(UNSET) == "UNSET"


def test_windows_acl_uses_absolute_tools_and_the_user_sid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Code-path check only (Windows is unverified here): argv shape and parsing."""
    import subprocess

    from neutralino import _platform

    calls: list[list[str]] = []

    def fake_run(argv: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        out = '"corp\\\\alice","S-1-5-21-1-2-3-1001"\r\n' if "whoami" in argv[0] else ""
        return subprocess.CompletedProcess(argv, 0, out, "")

    monkeypatch.setattr(_platform, "is_windows", lambda: True)
    monkeypatch.setattr(_platform.subprocess, "run", fake_run)
    monkeypatch.setenv("SYSTEMROOT", "C:\\Windows")
    _platform.secure_directory(tmp_path)
    assert calls[0][0].endswith("whoami.exe") and "System32" in calls[0][0]
    assert calls[1][0].endswith("icacls.exe") and "System32" in calls[1][0]
    assert calls[1][-1] == "*S-1-5-21-1-2-3-1001:(OI)(CI)F"
