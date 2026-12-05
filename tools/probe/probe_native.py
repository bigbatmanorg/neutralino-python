"""P00 probe: capture the real Neutralino wire protocol.

Run:  uv run python tools/probe/probe_native.py
Writes redacted fixtures to contracts/fixtures/native/ and a summary to
reports/p00-probe-results.json. Requires .upstream/ (see tools/fetch_upstream.py).

Runtimes without a window use browser mode (127.0.0.1, xdg-open stubbed by
harness.child_env), never cloud mode: cloud binds 0.0.0.0, which upstream does
not let us restrict, and would offer the native API, exec and the unconsumed
token to the network.
"""

from __future__ import annotations

import asyncio
import json
import os
import stat
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import quote

import websockets
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import InvalidStatus

sys.path.insert(0, str(Path(__file__).parent))
from harness import (
    HEADLESS_MODE,
    REPO,
    App,
    Redactor,
    base_config,
    child_env,
    crash_probes_allowed,
    no_core_dumps,
    temp_root,
    xvfb,
)

OUT = REPO / "contracts" / "fixtures" / "native"
EXT_ID = "org.neutralinopython.probe.backend"
results: dict[str, Any] = {"probe_version": 1, "binary": "neutralino-linux_x64 v6.11.0"}
fixtures: dict[str, Any] = {}


def url(port: int, connect_token: str, ext: str | None = EXT_ID, host: str = "127.0.0.1") -> str:
    q = f"connectToken={quote(connect_token)}"
    if ext is not None:
        q = f"extensionId={quote(ext)}&" + q
    return f"ws://{host}:{port}?{q}"


class Peer:
    """Minimal raw client that records every frame."""

    def __init__(self, ws: ClientConnection, token: str) -> None:
        self.ws = ws
        self.token = token
        self.frames: list[dict[str, Any]] = []
        self.responses: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self.events: list[dict[str, Any]] = []
        self.order: list[str] = []
        self.task = asyncio.create_task(self._reader())
        self.close_info: dict[str, Any] | None = None

    async def _reader(self) -> None:
        try:
            async for raw in self.ws:
                kind = "binary" if isinstance(raw, bytes) else "text"
                text = raw.decode() if isinstance(raw, bytes) else raw
                msg = json.loads(text)
                self.frames.append({"frame": kind, "message": msg})
                if "id" in msg and msg["id"] in self.responses:
                    self.order.append(msg["id"])
                    self.responses.pop(msg["id"]).set_result({"frame": kind, "message": msg})
                elif "event" in msg:
                    self.events.append(msg)
        except websockets.ConnectionClosed as e:
            self.close_info = {
                "code": e.rcvd.code if e.rcvd else None,
                "reason": e.rcvd.reason if e.rcvd else None,
                "sent_code": e.sent.code if e.sent else None,
            }
        finally:
            if self.close_info is None:
                rc = self.ws.close_code
                self.close_info = {"code": rc, "reason": self.ws.close_reason}

    async def call(
        self,
        method: str,
        data: Any = None,
        *,
        omit_data: bool = False,
        token: str | None = None,
        binary: bool = False,
        timeout: float = 5.0,
    ) -> dict[str, Any] | None:
        rid = str(uuid.uuid4())
        msg: dict[str, Any] = {"id": rid, "method": method, "accessToken": token or self.token}
        if not omit_data:
            msg["data"] = data
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self.responses[rid] = fut
        payload = json.dumps(msg)
        await self.ws.send(payload.encode() if binary else payload)
        try:
            return await asyncio.wait_for(fut, timeout)
        except TimeoutError:
            self.responses.pop(rid, None)
            return None

    async def send_raw(self, payload: str | bytes, wait: float = 1.5) -> list[dict[str, Any]]:
        before = len(self.frames)
        await self.ws.send(payload)
        await asyncio.sleep(wait)
        return self.frames[before:]


def mode_str(p: Path) -> str:
    return oct(stat.S_IMODE(p.stat().st_mode))


async def scenario_external(display: str) -> None:
    with temp_root("neu probe ü ") as root:
        app = App(root=root, config=base_config())
        app.write()
        (root / ".tmp").mkdir(mode=0o700)
        env = child_env(display)
        t0 = time.monotonic()
        app.start(env)
        try:
            await _scenario_external_body(app, root, t0)
        finally:
            app.stop()


async def _scenario_external_body(app: App, root: Path, t0: float) -> None:
    if True:
        auth = app.wait_auth()
        t_auth = time.monotonic() - t0
        red = Redactor()
        red.add(auth["nlToken"], "<TOKEN>")
        red.add(auth["nlConnectToken"], "<CONNECT_TOKEN>")
        red.add(str(root), "<APP_PATH>")
        red.add(auth["nlPort"], "<PORT>")
        assert app.proc is not None
        red.add(app.proc.pid, "<PID>")
        raw_auth_text = app.auth_file.read_text(encoding="utf-8")
        results["auth_file"] = {
            "path_relative_to_NL_PATH": ".tmp/auth_info.json",
            "keys": sorted(auth),
            "types": {k: type(v).__name__ for k, v in auth.items()},
            "file_mode": mode_str(app.auth_file),
            "tmp_dir_mode_precreated_0700": mode_str(root / ".tmp"),
            "trailing_newline": raw_auth_text.endswith("\n"),
            "connect_token_is_token_suffix": auth["nlToken"].split(".")[1]
            == auth["nlConnectToken"],
            "seconds_until_written": round(t_auth, 3),
        }
        fixtures["auth_info"] = red.obj(auth)
        port = int(auth["nlPort"])
        token = auth["nlToken"]
        ctoken = auth["nlConnectToken"]

        # ---------- connection admission ----------
        admission: dict[str, Any] = {}

        async def try_connect(u: str, **kw: Any) -> str:
            try:
                async with connect(u, open_timeout=5, **kw) as ws:
                    await ws.close()
                    return "accepted"
            except InvalidStatus as e:
                return f"rejected HTTP {e.response.status_code}"
            except Exception as e:
                return f"failed {type(e).__name__}"

        admission["unknown_extension_id"] = await try_connect(url(port, ctoken, "org.unknown"))
        admission["wrong_connect_token"] = await try_connect(url(port, "x" * len(ctoken)))
        admission["missing_connect_token"] = await try_connect(
            f"ws://127.0.0.1:{port}?extensionId={EXT_ID}"
        )
        admission["host_localhost"] = await try_connect(url(port, ctoken, host="localhost"))
        admission["host_header_spoofed"] = await try_connect(
            url(port, ctoken), additional_headers={"Host": f"evil.example:{port}"}
        )
        admission["origin_header_foreign"] = await try_connect(
            url(port, ctoken),
            origin="http://evil.example",  # type: ignore[arg-type]
        )
        admission["app_connection_without_extension_id"] = await try_connect(
            url(port, ctoken, ext=None)
        )
        results["admission"] = admission

        # ---------- main extension connection ----------
        ws = await connect(url(port, ctoken), open_timeout=5, max_size=64 * 1024 * 1024)
        peer = Peer(ws, token)
        await asyncio.sleep(1.0)
        results["events_on_connect"] = [e["event"] for e in peer.events]
        fixtures["events_on_connect"] = red.obj(peer.events[:])

        # is the frontend (WebKitGTK under Xvfb) connected?
        stats = await peer.call("extensions.getStats")
        fixtures["success_value_object"] = red.obj(stats)

        # wait for the page to connect so we can observe app events
        deadline = time.monotonic() + 15
        app_connected = False
        while time.monotonic() < deadline:
            if any(e["event"] == "appClientConnect" for e in peer.events):
                app_connected = True
                break
            await asyncio.sleep(0.1)
        results["webview_frontend_connected_under_xvfb"] = app_connected

        # duplicate backend check: runtime must not spawn any child
        children = subprocess.run(
            ["ps", "-o", "pid=,comm=", "--ppid", str(app.proc.pid)],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.split("\n")
        results["runtime_children_with_commandless_extension"] = [
            c.strip().split(None, 1)[1] for c in children if c.strip()
        ]

        captures: dict[str, Any] = {}

        async def cap(name: str, method: str, data: Any = None, **kw: Any) -> Any:
            r = await peer.call(method, data, **kw)
            captures[name] = red.obj(r) if r is not None else {"no_response_within_s": 5}
            return r

        await cap("success_string", "computer.getArch")
        await cap("success_void_window", "window.setTitle", {"title": "probé ✓"})
        await cap("success_string_window_title", "window.getTitle")
        await cap("success_bool", "window.isVisible")
        await cap("success_number", "app.getProcessId")
        await cap("success_null_clipboard_image", "clipboard.readImage")
        await cap("success_message_void", "debug.log", {"message": "probe", "type": "INFO"})
        await cap("success_array_empty", "filesystem.getWatchers")
        await cap("error_storage_missing_key", "storage.getData", {"key": "nokey"})
        await cap(
            "error_fs_missing_file", "filesystem.readFile", {"path": str(root / "missing.txt")}
        )
        await cap("error_unknown_method", "nosuch.method", {})
        await cap("error_unknown_method_in_namespace", "filesystem.nosuch", {})
        await cap("error_invalid_token", "computer.getArch", token="bad-token")
        await cap("error_missing_required_arg", "filesystem.readFile", {})
        await cap("error_wrong_arg_type", "window.move", {"x": "a", "y": 1})
        await cap("error_null_required_arg", "filesystem.readFile", {"path": None})
        await cap("data_omitted_entirely", "computer.getArch", omit_data=True)
        await cap("data_omitted_required_route", "server.unmount", omit_data=True)
        await cap("data_is_array", "computer.getArch", [1, 2])
        await cap("custom_get_methods", "custom.getMethods")
        await cap("app_get_config", "app.getConfig")
        await cap("os_get_env_missing", "os.getEnv", {"key": "NEU_PROBE_DOES_NOT_EXIST"})
        await cap("storage_set_data_null_removes", "storage.setData", {"key": "k1", "data": None})
        await cap("storage_set_then_get", "storage.setData", {"key": "k2", "data": ""})
        await cap("storage_get_empty_string", "storage.getData", {"key": "k2"})
        await cap("window_set_badge", "window.setBadge", {"count": 3})
        await cap("window_get_size", "window.getSize")
        await cap("os_get_envs_keys_only", "os.getLocaleInfo")
        # binary-frame request -> response frame kind
        r = await peer.call("computer.getArch", binary=True)
        results["binary_request_response_frame"] = r["frame"] if r else None
        # subsequent text request on same connection after binary
        r2 = await peer.call("computer.getArch")
        results["text_request_after_binary_response_frame"] = r2["frame"] if r2 else None

        # unicode + nul roundtrip through filesystem text and binary
        import base64

        p = str(root / "bin ü.dat")
        blob = bytes(range(256)) + "žluťoučký".encode()
        w = await peer.call(
            "filesystem.writeBinaryFile", {"path": p, "data": base64.b64encode(blob).decode()}
        )
        rb = await peer.call("filesystem.readBinaryFile", {"path": p})
        assert rb is not None and w is not None
        results["binary_roundtrip_exact"] = (
            base64.b64decode(rb["message"]["data"]["returnValue"]) == blob
        )
        tp = str(root / "text.txt")
        await peer.call("filesystem.writeFile", {"path": tp, "data": "a\u0000b ✓ \U0001f600"})
        rt = await peer.call("filesystem.readFile", {"path": tp})
        assert rt is not None
        results["text_with_nul_roundtrip"] = rt["message"]["data"]["returnValue"]
        # invalid utf-8 text file -> what does readFile return?
        Path(root / "bad.txt").write_bytes(b"ok\xff\xfeend")
        rbad = await peer.call("filesystem.readFile", {"path": str(root / "bad.txt")})
        assert rbad is not None
        results["invalid_utf8_file_readFile"] = rbad["message"]["data"]
        # invalid base64
        rinv = await peer.call(
            "filesystem.writeBinaryFile", {"path": str(root / "inv.bin"), "data": "!!!not base64"}
        )
        captures["invalid_base64_write"] = red.obj(rinv)
        results["invalid_base64_written_bytes"] = (
            (root / "inv.bin").read_bytes().hex() if (root / "inv.bin").exists() else None
        )

        # malformed frames: no response expected
        results["malformed_json_frames"] = red.obj(await peer.send_raw("{not json"))
        results["missing_id_frames"] = red.obj(
            await peer.send_raw(
                json.dumps({"method": "computer.getArch", "accessToken": token, "data": None})
            )
        )
        results["missing_access_token_frames"] = red.obj(
            await peer.send_raw(json.dumps({"id": "x1", "method": "computer.getArch"}))
        )
        results["numeric_id_frames"] = red.obj(
            await peer.send_raw(
                json.dumps({"id": 5, "method": "computer.getArch", "accessToken": token})
            )
        )
        results["invalid_utf8_frame"] = red.obj(await peer.send_raw(b"\xff\xfe"))
        results["connection_open_after_malformed"] = peer.close_info is None

        # concurrency & ordering
        ids_sent: list[str] = []
        futs = []
        for i in range(100):
            method = "computer.getArch" if i % 3 else "filesystem.getAbsolutePath"
            data = None if i % 3 else {"path": "."}
            futs.append(peer.call(method, data))
        rs = await asyncio.gather(*futs)
        results["concurrent_100_all_answered"] = all(r is not None for r in rs)
        ids_sent = [r["message"]["id"] for r in rs if r]
        results["concurrent_responses_in_request_order"] = (
            peer.order[-100:] == ids_sent if len(ids_sent) == 100 else None
        )

        # events
        before = len(peer.events)
        await peer.call("events.broadcast", {"event": "probeEventsBroadcast", "data": {"a": 1}})
        await peer.call("extensions.broadcast", {"event": "probeExtBroadcast", "data": [1, "x"]})
        await peer.call("app.broadcast", {"event": "probeAppBroadcast", "data": None})
        await peer.call(
            "extensions.dispatch", {"extensionId": EXT_ID, "event": "probeDispatch", "data": 0}
        )
        await peer.call("events.broadcast", {"event": "probeNoData"})
        await asyncio.sleep(0.5)
        evs = peer.events[before:]
        results["events_received_by_extension"] = [e["event"] for e in evs]
        fixtures["events_broadcast"] = red.obj(evs)
        r = await peer.call(
            "extensions.dispatch", {"extensionId": "org.unknown", "event": "x", "data": 1}
        )
        captures["error_dispatch_not_connected"] = red.obj(r)

        # watcher events interleaved with responses
        wdir = root / "watched"
        wdir.mkdir()
        wr = await peer.call("filesystem.createWatcher", {"path": str(wdir)})
        captures["watcher_create"] = red.obj(wr)
        before = len(peer.events)
        await peer.call("filesystem.writeFile", {"path": str(wdir / "a.txt"), "data": "x"})
        await asyncio.sleep(1.0)
        fixtures["event_watchFile"] = red.obj(
            [e for e in peer.events[before:] if e["event"] == "watchFile"]
        )
        assert wr is not None
        await cap(
            "watcher_remove",
            "filesystem.removeWatcher",
            {"id": wr["message"]["data"]["returnValue"]},
        )

        # file stream events
        sp = root / "stream.bin"
        sp.write_bytes(b"\x00\x01binary\xffdata" * 50)
        fo = await peer.call("filesystem.openFile", {"path": str(sp)})
        assert fo is not None
        fid = fo["message"]["data"]["returnValue"]
        before = len(peer.events)
        await peer.call(
            "filesystem.updateOpenedFile", {"id": fid, "event": "readAllBinary", "data": 256}
        )
        await asyncio.sleep(0.5)
        of = [e for e in peer.events[before:] if e["event"] == "openedFile"]
        fixtures["event_openedFile_binary"] = red.obj(of)
        await cap("opened_file_info", "filesystem.getOpenedFileInfo", {"id": fid})
        await peer.call("filesystem.updateOpenedFile", {"id": fid, "event": "close"})

        # process stream events
        before = len(peer.events)
        spn = await peer.call(
            "os.spawnProcess", {"command": "printf 'out\\n'; printf 'err\\n' >&2; exit 3"}
        )
        captures["spawn_process"] = red.obj(spn)
        await asyncio.sleep(1.0)
        fixtures["event_spawnedProcess"] = red.obj(
            [e for e in peer.events[before:] if e["event"] == "spawnedProcess"]
        )
        await cap("exec_command", "os.execCommand", {"command": "echo hi; exit 2"})
        await cap(
            "exec_command_envs_cwd",
            "os.execCommand",
            {"command": "pwd; echo $NEU_PROBE", "cwd": str(root), "envs": {"NEU_PROBE": "v"}},
        )

        # message size limits: write 20 MiB text
        big = "a" * (20 * 1024 * 1024)
        rbig = await peer.call(
            "filesystem.writeFile", {"path": str(root / "big.txt"), "data": big}, timeout=20
        )
        results["write_20MiB_ok"] = bool(rbig and rbig["message"]["data"].get("success"))
        rbr = await peer.call("filesystem.readFile", {"path": str(root / "big.txt")}, timeout=20)
        results["read_20MiB_ok"] = bool(
            rbr and len(rbr["message"]["data"]["returnValue"]) == len(big)
        )
        (root / "big.txt").unlink()

        # second extension connection with the same id
        ws2 = await connect(url(port, ctoken), open_timeout=5)
        peer2 = Peer(ws2, token)
        await asyncio.sleep(0.5)
        r_old = await peer.call("computer.getArch", timeout=3)
        before = len(peer.events) + len(peer2.events)
        await peer2.call(
            "extensions.dispatch", {"extensionId": EXT_ID, "event": "dupTest", "data": 1}
        )
        await asyncio.sleep(0.5)
        results["duplicate_id_connection"] = {
            "old_connection_still_answers_calls": r_old is not None,
            "dispatch_goes_to_old": any(e["event"] == "dupTest" for e in peer.events),
            "dispatch_goes_to_new": any(e["event"] == "dupTest" for e in peer2.events),
            "old_closed": peer.close_info is not None,
        }
        await ws2.close()
        await asyncio.sleep(0.5)
        r_after = await peer.call("extensions.getStats", timeout=3)
        results["duplicate_id_after_second_closes_stats"] = (
            r_after["message"]["data"]["returnValue"] if r_after else None
        )

        # app.exit in window mode crashes the Linux runtime (see probe_exit.py and
        # ADR-005); only exercise it when crash probes are explicitly allowed.
        if crash_probes_allowed():
            t_exit = time.monotonic()
            rexit = await peer.call("app.exit", {"code": 7}, timeout=5)
            await asyncio.sleep(0.2)
            try:
                rc = app.proc.wait(10)
            except subprocess.TimeoutExpired:
                rc = None
            await asyncio.sleep(0.2)
            results["app_exit"] = {
                "response": red.obj(rexit) if rexit else None,
                "process_exit_code": rc,
                "seconds_to_exit": round(time.monotonic() - t_exit, 3),
                "close": peer.close_info,
            }
        else:
            assert app.proc is not None
            os.killpg(app.proc.pid, 15)
            rc = app.proc.wait(10)
            await asyncio.sleep(0.3)
            results["sigterm_window_mode"] = {"process_exit_code": rc, "close": peer.close_info}
        fixtures["captures"] = captures
        results["runtime_stdout_tail"] = red.text(
            app.stdout_path.read_text(encoding="utf-8")[-2000:]
        )
        results["runtime_stderr_tail"] = red.text(
            app.stderr_path.read_text(encoding="utf-8")[-2000:]
        )
        results["auth_file_exists_after_exit"] = app.auth_file.exists()
        results["files_left_in_root"] = sorted(
            str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()
        )
        app.stop()


async def scenario_permissions(display: str) -> None:
    out: dict[str, Any] = {}
    variants = {
        "allowList_computer_getArch_only": {"nativeAllowList": ["computer.getArch"]},
        "blockList_computer_module": {"nativeBlockList": ["computer.*"]},
        "enableNativeAPI_false": {"enableNativeAPI": False},
        "commandAllowList_echo": {"commandAllowList": ["echo"]},
        "filesystemScopes_tmp_only": {"filesystemScopes": {"${NL_PATH}/scope": "read-write"}},
    }
    for name, override in variants.items():
        with temp_root() as root:
            app = App(root=root, config=base_config(defaultMode=HEADLESS_MODE, **override))
            app.config["modes"] = {}
            app.write()
            (root / "scope").mkdir()
            app.start(child_env(display))
            try:
                auth = app.wait_auth()
            except Exception as e:
                out[name] = {"start_error": str(e)}
                app.stop()
                continue
            ws = await connect(url(int(auth["nlPort"]), auth["nlConnectToken"]), open_timeout=5)
            peer = Peer(ws, auth["nlToken"])
            red = Redactor()
            red.add(str(root), "<APP_PATH>")
            res: dict[str, Any] = {}
            for m, d in [
                ("computer.getArch", None),
                ("computer.getMemoryInfo", None),
                ("os.getEnv", {"key": "HOME"}),
                ("os.execCommand", {"command": "echo ok"}),
                ("os.execCommand", {"command": "ls /"}),
                ("filesystem.readDirectory", {"path": str(root / "scope")}),
                ("filesystem.readDirectory", {"path": str(root)}),
                ("filesystem.readDirectory", {"path": str(root / "scope" / "..")}),
            ]:
                r = await peer.call(m, d)
                key = f"{m} {json.dumps(d)}" if d else m
                data = r["message"]["data"] if r else None
                if isinstance(data, dict) and "returnValue" in data:
                    data = {k: v for k, v in data.items() if k != "returnValue"} | {
                        "returnValue": "<omitted>"
                    }
                res[red.text(key)] = red.obj(data)
            out[name] = res
            await ws.close()
            app.stop()
    results["permission_policy_applies_to_extension_connection"] = out


async def scenario_stdin_bootstrap(display: str) -> None:
    with temp_root() as root:
        dump = root / "stdin_dump.json"
        script = root / "ext_probe.py"
        script.write_text(
            "import sys, json, os\n"
            "raw = sys.stdin.read()\n"
            "info = {'raw_len': len(raw), 'ends_with_newline': raw.endswith('\\n'),\n"
            "        'parsed': json.loads(raw), 'argv': sys.argv,\n"
            "        'cwd': os.getcwd(), 'env_has_NL_TOKEN': 'NL_TOKEN' in os.environ,\n"
            "        'stdin_eof_after_read': sys.stdin.read() == ''}\n"
            f"open({str(dump)!r}, 'w').write(json.dumps(info))\n",
            encoding="utf-8",
            newline="\n",
        )
        cfg = base_config(defaultMode=HEADLESS_MODE, exportAuthInfo=False)
        cfg["modes"] = {}
        cfg["extensions"] = [
            {"id": EXT_ID, "command": f'{sys.executable} -I "${{NL_PATH}}/ext_probe.py" --flag'}
        ]
        app = App(root=root, config=cfg)
        app.write()
        app.start(child_env(display))
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and not dump.exists():
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.2)
        info = json.loads(dump.read_text(encoding="utf-8"))
        p = info["parsed"]
        red = Redactor()
        red.add(p["nlToken"], "<TOKEN>")
        red.add(p["nlConnectToken"], "<CONNECT_TOKEN>")
        red.add(p["nlPort"], "<PORT>")
        red.add(str(root), "<APP_PATH>")
        red.add(sys.executable, "<PYTHON>")
        results["stdin_bootstrap"] = {
            "keys": sorted(p),
            "types": {k: type(v).__name__ for k, v in p.items()},
            "ends_with_newline": info["ends_with_newline"],
            "stdin_closed_after_payload": info["stdin_eof_after_read"],
            "argv": red.obj(info["argv"]),
            "cwd_is_app_path": info["cwd"] == str(root),
            "cwd": red.text(info["cwd"]),
            "env_has_NL_TOKEN": info["env_has_NL_TOKEN"],
            "auth_file_written_when_exportAuthInfo_false": app.auth_file.exists(),
        }
        fixtures["stdin_bootstrap"] = red.obj(p)
        app.stop()


async def scenario_path_semantics(display: str) -> None:
    """Where is the auth file when --path is not given and cwd differs?"""
    with temp_root() as root, temp_root() as cwd:
        cfg = base_config(defaultMode=HEADLESS_MODE)
        cfg["modes"] = {}
        app = App(root=root, config=cfg)
        app.write()
        env = child_env(display)
        proc = subprocess.Popen(
            [str(root / "neutralino-linux_x64")],
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            preexec_fn=no_core_dumps,
        )
        await asyncio.sleep(2.5)
        results["path_semantics_no_path_flag"] = {
            "auth_in_binary_dir": (root / ".tmp" / "auth_info.json").exists(),
            "auth_in_cwd": (cwd / ".tmp" / "auth_info.json").exists(),
        }
        os.killpg(proc.pid, 15)
        proc.wait(5)
        # --path and --config-file pointing outside
        with temp_root() as inst:
            (inst / "neutralino.config.json").write_text(
                json.dumps(cfg), encoding="utf-8", newline="\n"
            )
            proc = subprocess.Popen(
                [str(root / "neutralino-linux_x64"), f"--path={inst}", "--load-dir-res"],
                cwd=cwd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            await asyncio.sleep(2.5)
            results["path_semantics_path_flag"] = {
                "auth_in_path_dir": (inst / ".tmp" / "auth_info.json").exists(),
                "config_read_from_path_dir": (inst / ".tmp" / "auth_info.json").exists(),
            }
            os.killpg(proc.pid, 15)
            rc = proc.wait(5)
            results["sigterm_exit_code"] = rc


async def scenario_sigterm_close(display: str) -> None:
    with temp_root() as root:
        cfg = base_config(defaultMode=HEADLESS_MODE)
        cfg["modes"] = {}
        app = App(root=root, config=cfg)
        app.write()
        app.start(child_env(display))
        auth = app.wait_auth()
        ws = await connect(url(int(auth["nlPort"]), auth["nlConnectToken"]), open_timeout=5)
        peer = Peer(ws, auth["nlToken"])
        await asyncio.sleep(0.3)
        assert app.proc is not None
        os.killpg(app.proc.pid, 15)
        await asyncio.sleep(1.0)
        results["close_on_runtime_sigterm"] = peer.close_info
        app.stop()


async def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with xvfb() as x:
        results["xvfb_display_private"] = True
        await scenario_external(x.display)
        await scenario_permissions(x.display)
        await scenario_stdin_bootstrap(x.display)
        await scenario_path_semantics(x.display)
        await scenario_sigterm_close(x.display)
    for name, value in fixtures.items():
        (OUT / f"{name}.json").write_text(
            json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
        )
    (REPO / "reports" / "p00-probe-results.json").write_text(
        json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
    )
    print(json.dumps(results, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
