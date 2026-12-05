"""Write the reviewed P00 contracts besides the API inventory.

Outputs contracts/{upstream-lock,events,errors,globals,config}.json from the
upstream scan plus reviewed annotations below.

Run: uv run python tools/inventory/author_contracts.py
     uv run python tools/inventory/author_contracts.py --check   # CI: fail on drift
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
C = REPO / "contracts"
SCAN = json.loads((C / "upstream-scan.json").read_text(encoding="utf-8"))
UPSTREAM = REPO / ".upstream"
CHECK = "--check" in sys.argv[1:]
DRIFT: list[str] = []


def emit(path: Path, text: str) -> None:
    """Write ``text`` to ``path``, or in --check mode record a mismatch."""
    if CHECK:
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            DRIFT.append(path.relative_to(REPO).as_posix())
        return
    path.parent.mkdir(exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def write(name: str, doc: Any) -> None:
    emit(C / name, json.dumps(doc, indent=2, ensure_ascii=False) + "\n")


# ------------------------------------------------------------- upstream lock
CORE_ASSETS = {
    "neutralino-linux_x64": "b6ac7dec872810037a74cb64dcb3671c3cc955ecec4511fda22e9b57b4228a1e",
    "neutralino-linux_arm64": "fb4fb9b916bf107408c375237a9cf53247915fef1e2f060cf5bfcdd6512af9ad",
    "neutralino-linux_armhf": "5fc7347d405cb2f14b2ae52cfc625d43289694c534f6bf25dda2d0c95b00801a",
    "neutralino-mac_x64": "d4ff11e6c79c9b3b0ec23c086a9eb4f194b10412e1f9380ccf1d0df6752755f9",
    "neutralino-mac_arm64": "6e2d6daa9e7c37cf474a6962142f4d381dc81ad166e15cb38f00bf08afb79f4a",
    "neutralino-mac_universal": "f55eff80e7bdea916e19bf6cc21115299d1011dfb681225e68961bc10ebcdcb8",
    "neutralino-win_x64.exe": "878d5a7c5057adfbdfdb5ae6ae410e06a3246cb5c5dec34b9990c058b1330fa6",
}
lock = {
    "schema_version": 1,
    "verified_on": "2026-12-03",
    "verification": (
        "git ls-remote/clone of the tag, `gh release view --json assets` (GitHub-reported digest), "
        "download and local sha256sum; all three agreed. A hash proves integrity relative to this "
        "acquisition, not authenticity: upstream publishes no signatures."
    ),
    "core": {
        "repository": "https://github.com/neutralinojs/neutralinojs",
        "tag": "v6.11.0",
        "commit": "6bb1ec044ae25fa13bc1018fdc8b4ac7d12d3f4b",
        "license": "MIT (core) with bundled third-party notices in LICENSE",
        "release_published_at": "2026-11-30T09:59:53Z",
        "archive": {
            "name": "neutralinojs-v6.11.0.zip",
            "url": "https://github.com/neutralinojs/neutralinojs/releases/download/v6.11.0/"
            "neutralinojs-v6.11.0.zip",
            "size": 8030897,
            "sha256": "6f79cd5ade98a2c8bf0aefcf6f598d33ef8b7a3687fcabbe862f07ccec34c39e",
        },
        "binaries": {name: {"sha256": digest} for name, digest in CORE_ASSETS.items()},
        "platforms": {
            "linux-x86_64": "neutralino-linux_x64",
            "linux-aarch64": "neutralino-linux_arm64",
            "linux-armv7l": "neutralino-linux_armhf",
            "darwin-x86_64": "neutralino-mac_x64",
            "darwin-arm64": "neutralino-mac_arm64",
            "windows-amd64": "neutralino-win_x64.exe",
        },
        "unavailable_platforms": {
            "windows-arm64": "no official binary in the v6.11.0 archive",
        },
        "archive_contains_license": False,
    },
    "client": {
        "repository": "https://github.com/neutralinojs/neutralino.js",
        "tag": "v6.11.0",
        "commit": "6821907e9a051a748a00510398ac8975db66b991",
        "npm_package": "@neutralinojs/lib@6.11.0",
        "license": "MIT",
        "release_published_at": "2026-11-30T10:03:40Z",
        "assets": {
            "neutralino.js": {
                "size": 17712,
                "sha256": "d19626916ebe38515f789f26e05ebfec292b616cfa6e1e3b16397d2dfc4f3906",
            },
            "neutralino.mjs": {
                "size": 17910,
                "sha256": "40fa005ede707e73aaa8ca8331ad6e51622a48e2a4c57e8dfb8f80ca4cfa38a5",
            },
            "neutralino.d.ts": {
                "size": 21514,
                "sha256": "00901cd3c27b7283fc3b8ece07673e8356c5f2d556e985e3f1ec05d2a256f799",
            },
            "neutralino.d.mts": {
                "size": 21481,
                "sha256": "3eda049c414eb7792af58e139f92ca3dba2ddcf6f5bc000ee797c6f9af15db7e",
            },
            "index.js": {
                "size": 17992,
                "sha256": "392184cacb8fa1f51e89af03d3b4603ade9656c6269e5a04facb79958abebade",
            },
            "index.d.ts": {
                "size": 21481,
                "sha256": "3eda049c414eb7792af58e139f92ca3dba2ddcf6f5bc000ee797c6f9af15db7e",
            },
        },
        "embedded_commit_constant": "425c526c318342e0e5d0f17caceef2a53049eda4",
        "embedded_commit_note": (
            "src/api/init.ts hard-codes NL_CCOMMIT; it does not equal the tag commit. Recorded, "
            "not used for verification."
        ),
    },
    "build_tools": {
        "neu": {
            "npm_package": "@neutralinojs/neu",
            "version": "11.8.0",
            "integrity": "sha512-igT30urQMsn+uSRQSMuFT+cdL/K14n4SsKaEmFU0+rDCPtTswyNWV1Cob+a0Cc7WDBU0nDQh9RKoo/ShSYVU/A==",
            "role": "optional build-time resources.neu packer; never a runtime dependency",
        },
    },
}

# ------------------------------------------------------------------- events
EVENT_INFO: dict[str, dict[str, Any]] = {
    "ready": {
        "origin": "client-local",
        "payload": "none",
        "python": "not delivered; SDK uses AsyncClient readiness",
    },
    "serverOffline": {
        "origin": "client-local",
        "payload": "{code:'NE_CL_NSEROFF',message}",
        "python": "SDK lifecycle: ConnectionError / client.closed",
    },
    "extensionReady": {
        "origin": "client-local",
        "payload": "extensionId (string)",
        "python": "not delivered; derived by the client from extClientConnect",
    },
    "neuDev_reloadApp": {
        "origin": "neu dev tooling via extension broadcast",
        "payload": "none",
        "python": "delivered as a normal event if broadcast",
    },
    "appClientConnect": {
        "origin": "core",
        "payload": "number of app connections",
        "python": "delivered",
    },
    "appClientDisconnect": {
        "origin": "core",
        "payload": "number of app connections",
        "python": "delivered",
    },
    "clientConnect": {"origin": "core", "payload": "total connections", "python": "delivered"},
    "clientDisconnect": {"origin": "core", "payload": "total connections", "python": "delivered"},
    "extClientConnect": {
        "origin": "core",
        "payload": "extensionId (string)",
        "python": "delivered",
    },
    "extClientDisconnect": {
        "origin": "core",
        "payload": "extensionId (string)",
        "python": "delivered",
    },
    "openedFile": {
        "origin": "core",
        "payload": "{id, action: data|dataBinary|end, data}",
        "python": "delivered; dataBinary payload decoded to bytes by the SDK as the "
        "client does (base64 -> bytes)",
    },
    "watchFile": {
        "origin": "core",
        "payload": "{id, dir, filename, timestamp, action: add|delete|modified|moved, "
        "oldFilename?}",
        "python": "delivered",
    },
    "spawnedProcess": {
        "origin": "core",
        "payload": "{id, action: stdOut|stdErr|exit, data}",
        "python": "delivered",
    },
    "trayMenuItemClicked": {
        "origin": "core",
        "payload": "{id, text, isChecked, isDisabled}",
        "python": "delivered",
    },
    "mainMenuItemClicked": {
        "origin": "core (macOS menus)",
        "payload": "{id, text, isChecked, isDisabled}",
        "python": "delivered",
    },
    "windowClose": {"origin": "core window", "payload": "null", "python": "delivered"},
    "windowFocus": {"origin": "core window", "payload": "null", "python": "delivered"},
    "windowBlur": {"origin": "core window", "payload": "null", "python": "delivered"},
    "windowFullScreenEnter": {"origin": "core window", "payload": "null", "python": "delivered"},
    "windowFullScreenExit": {
        "origin": "core window",
        "payload": "null",
        "python": "delivered",
        "doc_discrepancy": "docs historically spell it windowFullScreenExit; "
        "the pinned source dispatches exactly this name",
    },
    "windowMinimize": {"origin": "core window", "payload": "null", "python": "delivered"},
    "windowRestore": {"origin": "core window", "payload": "null", "python": "delivered"},
    "windowShow": {"origin": "core window", "payload": "null", "python": "delivered"},
    "windowHide": {"origin": "core window", "payload": "null", "python": "delivered"},
    "windowMaximize": {"origin": "core window", "payload": "null", "python": "delivered"},
    "newWindowRequest": {
        "origin": "core window (newWindowPolicy)",
        "payload": "url (string)",
        "python": "delivered",
    },
    "filesDropped": {
        "origin": "core window (emitDropEvents)",
        "payload": "array of paths",
        "python": "delivered",
    },
}
events = {
    "schema_version": 1,
    "wire_shape": {"event": "<name>", "data": "<payload or null>"},
    "routing": {
        "events.broadcast": "every app and extension connection (probe: received by the sender)",
        "extensions.broadcast": "extension connections only",
        "app.broadcast": "app (frontend) connections only; not received by extensions (probe)",
        "extensions.dispatch": "one extension connection by id",
        "core events (events::dispatch)": "every app and extension connection",
    },
    "sdk_reserved": ["neutralino.sdk.rpc.v1"],
    "events": [],
}
for e in SCAN["events"]:
    info = EVENT_INFO.get(e["event"])
    if info is None:
        raise SystemExit(f"event {e['event']} has no reviewed disposition")
    events["events"].append({"event": e["event"], "sources": e["sources"], **info})

# ------------------------------------------------------------------- errors
ERROR_ORIGIN = {
    "NE_CL": "client",
    "NE_UP": "client (updater)",
    "NE_WD": "client (draggable regions)",
}
errors_doc: dict[str, Any] = {
    "schema_version": 1,
    "wire_shape": {"data": {"error": {"code": "NE_XX_XXXXXXX", "message": "string"}}},
    "notes": [
        "Missing or mistyped required arguments produce NE_RT_NATRTER with message "
        "'Native method execution error occurred. Required parameter is missing: <name>'; a type "
        "error yields an empty <name> (probe).",
        "Malformed JSON, a missing/non-string id, method or accessToken produce NO response; the "
        "runtime logs NE_SR_UNBPARS (probe). The SDK never sends such frames and times out "
        "otherwise.",
        "Client-only codes in .d.ts that the pinned core never emits: NE_FS_RMDIRER, "
        "NE_FS_FILRMER, NE_FS_COPYFER, NE_FS_MOVEFER (stale type union).",
    ],
    "codes": [],
}
core_codes = set()
for e in SCAN["errors"]:
    origin = "core" if any(s.startswith("core:") for s in e["sources"]) else None
    if origin:
        core_codes.add(e["code"])
    else:
        origin = ERROR_ORIGIN.get(e["code"][:5], "client type declaration only")
    if e["code"] in {"NE_FS_RMDIRER", "NE_FS_FILRMER", "NE_FS_COPYFER", "NE_FS_MOVEFER"}:
        origin = "client type declaration only (never emitted)"
    if e["code"] == "NE_EX_EXTNOTL":
        origin = "client (extensions.dispatch)"
    errors_doc["codes"].append({"code": e["code"], "origin": origin, "sources": e["sources"]})

# ------------------------------------------------------------------ globals
GLOBAL_INFO: dict[str, dict[str, Any]] = {
    "NL_OS": {"python": "computer.get_os_info()/platform; not sent to extensions"},
    "NL_ARCH": {"python": "computer.get_arch()"},
    "NL_VERSION": {"python": "pinned runtime version known to the SDK lock; not on the wire"},
    "NL_COMMIT": {"python": "not available over the extension protocol"},
    "NL_APPID": {"python": "app.get_config()['applicationId'] (runtime sanitises it)"},
    "NL_APPVERSION": {"python": "app.get_config()['version']"},
    "NL_PORT": {"python": "credentials.port"},
    "NL_MODE": {"python": "app.get_config()['defaultMode']"},
    "NL_TOKEN": {
        "python": "credentials.token (secret: never logged, never in repr)",
        "secret": True,
    },
    "NL_CWD": {"python": "not available over the extension protocol"},
    "NL_ARGS": {"python": "Application.runtime_argv for SDK-launched runtimes only"},
    "NL_PATH": {"python": "Application.app_path for SDK-launched runtimes only"},
    "NL_DATAPATH": {"python": "not available over the extension protocol"},
    "NL_PID": {"python": "app.get_process_id()"},
    "NL_RESMODE": {"python": "not available over the extension protocol"},
    "NL_EXTENABLED": {"python": "always true for a connected extension"},
    "NL_CMETHODS": {"python": "custom.get_methods()"},
    "NL_WSAVSTLOADED": {"python": "not available over the extension protocol"},
    "NL_CONFIGFILE": {"python": "not available over the extension protocol"},
    "NL_LOCALE": {"python": "os.get_locale_info()['locale']"},
    "NL_COMPDATA": {"python": "not available over the extension protocol"},
    "NL_CVERSION": {"python": "frontend-only (client sets it)"},
    "NL_CCOMMIT": {"python": "frontend-only (client sets it)"},
    "NL_GINJECTED": {"python": "frontend-only"},
    "NL_CINJECTED": {"python": "frontend-only"},
    "NL_<globalVariables key>": {"python": "app.get_config()['globalVariables']"},
}
globals_doc: dict[str, Any] = {"schema_version": 1, "globals": []}
for g in SCAN["globals"]:
    info = GLOBAL_INFO.get(g["global"])
    if info is None:
        raise SystemExit(f"global {g['global']} has no disposition")
    globals_doc["globals"].append({"global": g["global"], "sources": g["sources"], **info})

# ------------------------------------------------------------------- config
schema = json.loads(
    (UPSTREAM / "core" / "schemas" / "neutralino.config.schema.json").read_text(encoding="utf-8")
)
schema_top = sorted(schema["properties"])
source_keys = sorted({k["key"] for k in SCAN["config_keys"]})
config_doc: dict[str, Any] = {
    "schema_version": 1,
    "file_name": "neutralino.config.json",
    "upstream_schema": "core schemas/neutralino.config.schema.json (copied into "
    "contracts/upstream/neutralino.config.schema.json)",
    "precedence": "modes.<mode>.<key> overrides <key> (settings::getOptionForCurrentMode); CLI "
    "flags are applied as JSON patches over the file before reading; flags in the alias set "
    "also patch every modes.<mode>.<key>.",
    "schema_top_level_keys": schema_top,
    "source_read_keys": source_keys,
    "keys_read_by_source_missing_from_schema": sorted(
        set(source_keys)
        - set(schema_top)
        - {"height", "width", "x", "y", "maximize", "injectScript"}
    ),
    "keys_in_schema_not_read_by_source": sorted(set(schema_top) - set(source_keys) - {"$schema"}),
    "cli_flags": SCAN["cli_flags"],
    "sdk_backend_owned_overrides": {
        "enableServer": True,
        "enableNativeAPI": True,
        "enableExtensions": True,
        "exportAuthInfo": True,
        "port": 0,
        "extensions": "append {id: <unique sdk id>} with no command",
        "note": "Applied to a private copy of the config in the instance directory; unknown keys "
        "are preserved (ADR-004).",
    },
}

write("upstream-lock.json", lock)
write("events.json", events)
write("errors.json", errors_doc)
write("globals.json", globals_doc)
write("config.json", config_doc)
emit(
    C / "upstream" / "neutralino.config.schema.json",
    (UPSTREAM / "core" / "schemas" / "neutralino.config.schema.json").read_text(encoding="utf-8"),
)
if CHECK:
    if DRIFT:
        print(
            "contracts drifted from upstream-scan.json/pinned sources (re-run "
            "tools/inventory/author_contracts.py and review): " + ", ".join(DRIFT),
            file=sys.stderr,
        )
        raise SystemExit(1)
    print("contracts match the upstream scan")
else:
    print("contracts written; core error codes:", len(core_codes))
