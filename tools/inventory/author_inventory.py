"""Editable, reviewed source of contracts/api-inventory.json.

Every native route registered by the pinned core router and every export of
the pinned official client appears here exactly once with a disposition.
The argument lists come from reading each controller in
.upstream/core/api/**.cpp (what the native side actually reads), cross-checked
with the client's transformation in .upstream/client/src/api/*.ts.

`tools/inventory/check_inventory.py` verifies the generated JSON against
contracts/upstream-scan.json; ``--check`` verifies that the committed JSON is
exactly what this file generates (CI runs both).

Run: uv run python tools/inventory/author_inventory.py [--check] [--out PATH]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
SCAN = json.loads((REPO / "contracts" / "upstream-scan.json").read_text(encoding="utf-8"))
OUT = REPO / "contracts" / "api-inventory.json"

ROUTE_SRC = {r["route"]: r for r in SCAN["routes"]}
EXPORT_SRC = {e["export"]: e for e in SCAN["client_exports"]}

ALL_MODES = ["window", "browser", "cloud", "chrome"]
DESKTOP_OS = ["linux", "windows", "darwin", "freebsd"]


def snake(name: str) -> str:
    s = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", name)
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", s)
    return s.lower()


def a(
    name: str,
    type_: str,
    required: bool = True,
    *,
    py: str | None = None,
    default: Any = "<omit>",
    encode: str | None = None,
    doc: str = "",
    pos: bool = False,
) -> dict[str, Any]:
    """An argument. `default` "<omit>" means: omitted from the wire when UNSET."""
    return {
        "name": name,
        "python_name": py or snake(name),
        "type": type_,
        "required": required,
        "default": None if required else default,
        "encode": encode,
        "doc": doc,
        "positional": required or pos,
    }


entries: list[dict[str, Any]] = []


def entry(
    ns: str,
    name: str,
    *,
    category: str,
    args: list[dict[str, Any]] | None = None,
    returns: str = "void",
    decode: str | None = None,
    route: str | None = "<same>",
    export: str | None = "<same>",
    wire: list[str] | None = None,
    python: str | None = "<snake>",
    python_kind: str = "generated",
    data_shape: str = "object",
    safety: str = "safe",
    modes: list[str] | None = None,
    os_: list[str] | None = None,
    errors: list[str] | None = None,
    events: list[str] | None = None,
    status: str | None = None,
    notes: str = "",
    response: str = "standard",
) -> None:
    eid = f"{ns}.{name}" if ns != "init" else "init"
    route_name = eid if route == "<same>" else route
    export_name = eid if export == "<same>" else export
    if route_name is not None and route_name not in ROUTE_SRC:
        raise SystemExit(f"{eid}: route {route_name} not in scan")
    if export_name is not None and export_name not in EXPORT_SRC:
        raise SystemExit(f"{eid}: export {export_name} not in scan")
    refs: dict[str, str] = {}
    if route_name:
        refs["core"] = ROUTE_SRC[route_name]["source"]
        refs["controller"] = ROUTE_SRC[route_name]["controller"]
    if export_name:
        refs["client"] = EXPORT_SRC[export_name]["source"]
    py_name = snake(name) if python == "<snake>" else python
    if status is None:
        if py_name is None:
            status = "js-only" if category == "browser-only" else "unsupported"
        elif python_kind == "sdk-equivalent":
            status = "sdk-equivalent"
        else:
            status = "wrapped"
    entries.append(
        {
            "id": eid,
            "namespace": ns,
            "upstream_name": name,
            "category": category,
            "native_route": route_name,
            "client_export": export_name,
            "wire_methods": wire if wire is not None else ([route_name] if route_name else []),
            "data_shape": data_shape,
            "args": args or [],
            "returns": returns,
            "decode": decode,
            "response": response,
            "errors": errors or [],
            "events": events or [],
            "modes": modes or (["window"] if ns == "window" and route_name else ALL_MODES),
            "os": os_ or DESKTOP_OS,
            "python": {"namespace": ns, "name": py_name, "kind": python_kind},
            "safety": safety,
            "status": status,
            "refs": refs,
            "notes": notes,
        }
    )


def native(ns: str, name: str, **kw: Any) -> None:
    entry(ns, name, category="native", **kw)


# --------------------------------------------------------------------- app
native(
    "app",
    "exit",
    args=[a("code", "int", False)],
    safety="process-exit",
    response="none",
    python_kind="handwritten",
    notes="No response is ever sent: the runtime exits (cloud/browser: std::exit(code)). In window "
    "mode on Linux the pinned runtime crashes (SIGSEGV/SIGABRT) instead of exiting with `code` "
    "(ADR-005). The wrapper completes when the connection closes.",
)
native(
    "app",
    "killProcess",
    safety="process-exit",
    response="none",
    python_kind="handwritten",
    notes="Runtime raises SIGINT on itself (POSIX) / TerminateProcess 137 (Windows). No response.",
)
native("app", "getProcessId", returns="int")
native(
    "app",
    "getConfig",
    returns="JSONObject",
    notes="Returns the effective config (file + CLI overrides) including credentials-free fields.",
)
native(
    "app",
    "broadcast",
    args=[a("event", "str"), a("data", "JSON", False, pos=True)],
    notes="Delivered to app (frontend) connections only; extensions do not receive it (probe).",
)
native(
    "app",
    "readProcessInput",
    args=[a("readAll", "bool", False, pos=True)],
    returns="str",
    safety="blocks-runtime",
    notes="Reads the runtime's own stdin on the server thread; blocks every native call until a "
    "line or EOF arrives. SDK-launched runtimes get stdin=DEVNULL, so it returns ''.",
)
native("app", "writeProcessOutput", args=[a("data", "str")], safety="runtime-stdio")
native("app", "writeProcessError", args=[a("data", "str")], safety="runtime-stdio")
entry(
    "app",
    "restartProcess",
    category="client-helper",
    route=None,
    args=[a("args", "str", False, doc="Extra arguments appended to NL_ARGS")],
    wire=["os.execCommand", "app.exit"],
    python_kind="handwritten",
    safety="process-exit",
    notes="Client joins window.NL_ARGS, runs it with os.execCommand({background:true}) then calls "
    "app.exit(). NL_ARGS is a frontend global, so the Python wrapper needs the runtime argv "
    "(known to Application; Extension callers must pass argv=). Inherits the window-mode exit "
    "crash (ADR-005). Application.restart() is the supervised SDK equivalent.",
)

# ------------------------------------------------------------------ window
W = "window"
native(
    W,
    "setTitle",
    args=[a("title", "str")],
    safety="window",
    notes="Native defaults title to '' when omitted; the client always sends it.",
)
native(W, "getTitle", returns="str", safety="window")
for n in [
    "maximize",
    "unmaximize",
    "minimize",
    "unminimize",
    "show",
    "hide",
    "setFullScreen",
    "exitFullScreen",
    "focus",
    "center",
]:
    native(W, n, safety="window")
for n in ["isMaximized", "isMinimized", "isVisible", "isFullScreen"]:
    native(W, n, returns="bool", safety="window")
native(
    W,
    "setIcon",
    args=[a("icon", "str", doc="Resource path, e.g. /resources/icon.png")],
    safety="window",
)
native(
    W,
    "setBadge",
    args=[a("count", "int")],
    export=None,
    safety="window",
    os_=["windows", "darwin"],
    notes="Native route with no official client export at v6.11.0; count must be a JSON integer. "
    "Silent no-op on Linux and FreeBSD: the pinned core discards the count there "
    "(window.cpp:1023-1024, `(void)count`), so the call succeeds and nothing is shown.",
)
native(W, "move", args=[a("x", "int"), a("y", "int")], safety="window")
native(
    W,
    "beginDrag",
    args=[
        a("screenX", "int", False, default=0, pos=True),
        a("screenY", "int", False, default=0, pos=True),
    ],
    safety="window-input",
    notes="Client sends screenX/screenY (default 0); the native controller ignores them and starts "
    "a native drag at the pointer. Meaningful only during a pointer press.",
)
entry(
    W,
    "setSize",
    category="client-helper",
    route="window.setSize",
    args=[
        a(k, "int", False)
        for k in ["width", "height", "minWidth", "minHeight", "maxWidth", "maxHeight"]
    ]
    + [a("resizable", "bool", False)],
    wire=["window.getSize", "window.setSize"],
    python_kind="handwritten",
    safety="window",
    notes="Client first calls window.getSize and merges the given options over it, then sends the "
    "merged object to window.setSize. The wrapper reproduces both calls.",
)
native(W, "getSize", returns="WindowSize", safety="window")
native(W, "getPosition", returns="WindowPosition", safety="window")
native(
    W,
    "setAlwaysOnTop",
    args=[a("onTop", "bool")],
    safety="window",
    notes="Native defaults onTop to true when omitted.",
)
native(
    W,
    "setBorderless",
    args=[a("borderless", "bool")],
    safety="window",
    notes="Native defaults borderless to true when omitted.",
)
native(W, "snapshot", args=[a("path", "path")], safety="window-fs", errors=["NE_WI_UNBSWSR"])
native(
    W,
    "setMainMenu",
    args=[a("menu", "list[WindowMenuItem]")],
    data_shape="array:menu",
    safety="window",
    events=["mainMenuItemClicked"],
    notes="The data payload is the menu array itself, not an object. On Linux and FreeBSD the "
    "pinned core packs a GTK menu bar at the top of the window, above the webview, replacing the "
    "previous one (window.cpp:1366-1378); on macOS it sets the application main menu, on Windows "
    "the window menu.",
)
native(
    W,
    "print",
    safety="window-gui",
    notes="Opens the webview print dialog; blocks until dismissed. Manual gate.",
)
entry(
    W,
    "create",
    category="client-helper",
    route=None,
    args=[a("url", "str"), a("options", "WindowCreateOptions", False)],
    wire=["os.execCommand"],
    python_kind="handwritten",
    safety="process-spawn",
    notes="Spawns a new runtime process with os.execCommand({background:true}) built from NL_ARGS "
    "(argv[0], --path=, --debug-mode, --load-dir-res) + --url + --window-* flags. Returns the "
    "execCommand result. The child is a separate runtime with its own token; the parent socket "
    "cannot address it (ADR-008). The SDK-managed equivalent is app.windows.create().",
)
entry(
    W,
    "setDraggableRegion",
    category="browser-only",
    route=None,
    python=None,
    notes="DOM pointer listener that calls window.beginDrag; use the official JS client.",
)
entry(
    W,
    "unsetDraggableRegion",
    category="browser-only",
    route=None,
    python=None,
    notes="DOM helper; use the official JS client.",
)

# ---------------------------------------------------------------- computer
C = "computer"
native(C, "getMemoryInfo", returns="MemoryInfo")
native(C, "getArch", returns="str")
native(C, "getKernelInfo", returns="KernelInfo")
native(C, "getOSInfo", returns="OSInfo", python="get_os_info")
native(C, "getCPUInfo", returns="CPUInfo", python="get_cpu_info")
native(
    C,
    "getGPUs",
    returns="list[GPUInfo]",
    python="get_gpus",
    notes="Native keys (id, deviceId, vendorId, vendor, dedicatedMemory, sharedMemory) differ from "
    "the client .d.ts (ADR-007); the native shape is authoritative.",
)
native(C, "getDisplays", returns="list[Display]", safety="display")
native(
    C,
    "getDisks",
    returns="list[Disk]",
    notes="Returns an array (client .d.ts says Disk); native adds mountPoint. On Linux the "
    "pinned runtime fails it with NE_RT_NATRTER on every call when a whole block device has "
    "no device link in /sys/class/block (LVM dm-*, zram swap); handle that error "
    "(VERIFY-CI-001).",
)
native(C, "getMousePosition", returns="MousePosition", safety="display")
native(C, "getHostname", returns="str")
native(C, "getMachineId", returns="str")
native(
    C,
    "setMousePosition",
    args=[a("x", "int"), a("y", "int")],
    safety="input-simulation",
    errors=["NE_CO_UNLTOSC"],
)
native(
    C,
    "setMouseGrabbing",
    args=[a("grabbing", "bool")],
    safety="input-simulation",
    errors=["NE_CO_UNLTOMG"],
    notes="Native defaults grabbing to true when omitted.",
)
native(
    C,
    "sendKey",
    args=[a("key", "int"), a("state", "str", False, pos=True)],
    safety="input-simulation",
    errors=["NE_CO_UNLTOSK"],
    notes="state: press | down | up (native default press). key is a platform key code: X11 keycode on Linux (returns NE_CO_UNLTOSK under Wayland), virtual-key on Windows, CGKeyCode on macOS.",
)
native(
    C,
    "getNetworkInterfaces",
    returns="dict[str, list[NetworkInterface]]",
    errors=["NE_CO_UNLTONI"],
    notes="Object keyed by interface name. Upstream bug: the Linux MAC update loop assigns the "
    "last seen MAC to every interface entry.",
)

# ------------------------------------------------------------------- debug
native(
    "debug",
    "log",
    args=[a("message", "str"), a("type", "str", False, pos=True)],
    notes="type: INFO | WARNING | ERROR | DEBUG (native default INFO).",
)

# -------------------------------------------------------------- filesystem
F = "filesystem"
native(
    F,
    "createDirectory",
    args=[a("path", "path")],
    safety="fs-write",
    errors=["NE_FS_DIRCRER", "NE_FS_SCOPERR"],
)
native(
    F,
    "remove",
    args=[a("path", "path")],
    safety="fs-write",
    errors=["NE_FS_REMVERR", "NE_FS_SCOPERR"],
)
native(
    F,
    "readFile",
    args=[a("path", "path"), a("pos", "int", False), a("size", "int", False)],
    returns="str",
    safety="fs-read",
    errors=["NE_FS_FILRDER", "NE_FS_SCOPERR"],
    notes="Invalid UTF-8 bytes are replaced with U+FFFD by the runtime (probe). Use "
    "read_binary_file for exact bytes.",
)
native(
    F,
    "readBinaryFile",
    args=[a("path", "path"), a("pos", "int", False), a("size", "int", False)],
    returns="bytes",
    decode="base64",
    safety="fs-read",
    errors=["NE_FS_FILRDER", "NE_FS_SCOPERR"],
)
native(
    F,
    "writeFile",
    args=[a("path", "path"), a("data", "str")],
    safety="fs-write",
    errors=["NE_FS_FILWRER", "NE_FS_SCOPERR"],
)
native(
    F,
    "appendFile",
    args=[a("path", "path"), a("data", "str")],
    safety="fs-write",
    errors=["NE_FS_FILWRER", "NE_FS_SCOPERR"],
)
native(
    F,
    "writeBinaryFile",
    args=[a("path", "path"), a("data", "bytes", encode="base64")],
    safety="fs-write",
    errors=["NE_FS_FILWRER", "NE_FS_SCOPERR"],
    notes="The runtime silently writes an empty file for invalid base64; the SDK always encodes "
    "bytes itself.",
)
native(
    F,
    "appendBinaryFile",
    args=[a("path", "path"), a("data", "bytes", encode="base64")],
    safety="fs-write",
    errors=["NE_FS_FILWRER", "NE_FS_SCOPERR"],
)
native(
    F,
    "openFile",
    args=[a("path", "path")],
    returns="int",
    safety="fs-read",
    errors=["NE_FS_FILOPER", "NE_FS_SCOPERR"],
    events=["openedFile"],
    notes="Upstream allocates ids as openedFiles.size(); an id can be reused after close.",
)
native(
    F,
    "createWatcher",
    args=[a("path", "path")],
    returns="int",
    safety="fs-read",
    errors=["NE_FS_UNLCWAT", "NE_FS_SCOPERR"],
    events=["watchFile"],
)
native(
    F,
    "removeWatcher",
    args=[a("id", "int", py="watcher_id")],
    returns="int",
    safety="fs-read",
    errors=["NE_FS_NOWATID"],
)
native(F, "getWatchers", returns="list[Watcher]")
native(
    F,
    "updateOpenedFile",
    args=[a("id", "int", py="file_id"), a("event", "str"), a("data", "JSON", False, pos=True)],
    safety="fs-read",
    errors=["NE_FS_UNLTOUP"],
    events=["openedFile"],
    notes="event: read | readAll | readBinary | readAllBinary (data=chunk size) | seek (data=pos) "
    "| close.",
)
native(F, "getOpenedFiles", returns="list[int]")
native(
    F,
    "getOpenedFileInfo",
    args=[a("id", "int", py="file_id")],
    returns="OpenedFileInfo",
    errors=["NE_FS_UNLTFOP"],
)
native(
    F,
    "readDirectory",
    args=[a("path", "path"), a("recursive", "bool", False)],
    returns="list[DirectoryEntry]",
    safety="fs-read",
    errors=["NE_FS_NOPATHE", "NE_FS_SCOPERR"],
    notes="On a scope error the response carries both error and an empty returnValue; the "
    "error wins.",
)
native(
    F,
    "copy",
    args=[
        a("source", "path"),
        a("destination", "path"),
        a("recursive", "bool", False),
        a("overwrite", "bool", False),
        a("skip", "bool", False),
    ],
    safety="fs-write",
    errors=["NE_FS_COPYERR", "NE_FS_SCOPERR"],
    notes="Native defaults: recursive=true, overwrite=true, skip=false.",
)
native(
    F,
    "move",
    args=[a("source", "path"), a("destination", "path")],
    safety="fs-write",
    errors=["NE_FS_MOVEERR", "NE_FS_SCOPERR"],
)
native(
    F,
    "getStats",
    args=[a("path", "path")],
    returns="Stats",
    safety="fs-read",
    errors=["NE_FS_NOPATHE", "NE_FS_SCOPERR"],
)
native(F, "getAbsolutePath", args=[a("path", "path")], returns="str")
native(
    F,
    "getRelativePath",
    args=[a("path", "path"), a("base", "path", False, pos=True)],
    returns="str",
)
native(F, "getPathParts", args=[a("path", "path")], returns="PathParts")
native(
    F,
    "getPermissions",
    args=[a("path", "path")],
    returns="Permissions",
    safety="fs-read",
    errors=["NE_FS_SCOPERR"],
)
native(
    F,
    "setPermissions",
    args=[
        a("path", "path"),
        a("permissions", "PermissionsInput", doc="Spread into the payload"),
        a("mode", "str", False, pos=True, doc="ADD | REPLACE | REMOVE"),
    ],
    data_shape="object:spread=permissions",
    returns="int",
    safety="fs-write",
    errors=["NE_FS_UNLSTPR", "NE_FS_SCOPERR"],
    notes="The client spreads the permissions object into the payload and types the result void; "
    "the native route returns the requested permission bits as an integer (std::filesystem::perms).",
)
native(
    F,
    "getJoinedPath",
    args=[a("paths", "list[str]", doc="Variadic in Python")],
    returns="str",
    python_kind="handwritten",
    notes="Client takes ...paths; wire field is `paths`.",
)
native(F, "getNormalizedPath", args=[a("path", "path")], returns="str")
native(F, "getUnnormalizedPath", args=[a("path", "path")], returns="str")
native(
    F,
    "access",
    args=[a("path", "path"), a("mode", "int", False, pos=True)],
    safety="fs-read",
    errors=["NE_FS_ACSFAIL", "NE_FS_SCOPERR"],
    notes="mode: F_OK=0 R_OK=4 W_OK=2 X_OK=1. Success means accessible; failure raises.",
)
native(
    F,
    "chmod",
    args=[a("path", "path"), a("mode", "int")],
    safety="fs-write",
    errors=["NE_FS_CHMDERR", "NE_FS_SCOPERR"],
)
native(
    F,
    "chown",
    args=[a("path", "path"), a("uid", "int"), a("gid", "int")],
    safety="fs-write",
    errors=["NE_FS_CHWNERR", "NE_FS_SCOPERR"],
)

# ---------------------------------------------------------------------- os
O = "os"
# permission.cpp hasCommandExecutionAccess + helpers.cpp tokenizeCommand. Native
# evidence with commandAllowList ["echo"]: `echo "$(id -u)"` runs the
# substitution, `echo '$(id -u)'` prints it literally, `echo $(id -u)` is refused.
COMMAND_ALLOW_LIST_NOTE = (
    "commandAllowList matches the first token only and rejects shell metacharacters "
    "(; | & > < $ ` ( ) { }, backslash, newline) only outside quotes: a quoted substitution such as "
    'echo "$(id -u)" passes the check for an allowed `echo` and the shell then runs it. '
    "The allow list is not a sandbox; never pass untrusted input in the command."
)
native(
    O,
    "execCommand",
    args=[
        a("command", "str"),
        a("stdIn", "str", False, py="stdin"),
        a("background", "bool", False),
        a("cwd", "path", False),
        a("envs", "dict[str, str]", False),
    ],
    returns="ExecCommandResult",
    safety="process-spawn",
    errors=["NE_OS_CMDNALW"],
    notes="Runs the command with /bin/sh -c (POSIX). " + COMMAND_ALLOW_LIST_NOTE + " `envs` is "
    "read natively although absent from the client .d.ts; the client spreads options so it is "
    "forwarded.",
)
native(
    O,
    "spawnProcess",
    args=[a("command", "str"), a("cwd", "path", False), a("envs", "dict[str, str]", False)],
    returns="SpawnedProcess",
    safety="process-spawn",
    errors=["NE_OS_CMDNALW"],
    events=["spawnedProcess"],
    notes="Starts the command with /bin/sh -c (POSIX). " + COMMAND_ALLOW_LIST_NOTE,
)
native(
    O,
    "updateSpawnedProcess",
    args=[a("id", "int", py="process_id"), a("event", "str"), a("data", "JSON", False, pos=True)],
    safety="process-spawn",
    errors=["NE_OS_UNLTOUP"],
    notes="event: stdIn (data=str) | stdInEnd | exit. exit sends SIGINT to the child's process "
    "group (POSIX); the child creates that group right after fork, so an exit sent immediately "
    "after spawnProcess can be lost (observed).",
)
native(O, "getSpawnedProcesses", returns="list[SpawnedProcess]")
native(
    O, "getEnv", args=[a("key", "str")], returns="str", notes="Missing variables return '' (probe)."
)
native(
    O,
    "setEnv",
    args=[a("key", "str"), a("value", "str")],
    safety="runtime-state",
    errors=["NE_OS_UNLTOUV"],
    notes="Changes the runtime process environment.",
)
native(O, "getEnvs", returns="dict[str, str]")
native(O, "getLocaleInfo", returns="LocaleInfo")
native(
    O,
    "showOpenDialog",
    args=[
        a("title", "str", False, pos=True),
        a("multiSelections", "bool", False),
        a("filters", "list[FileFilter]", False),
        a("defaultPath", "path", False),
    ],
    returns="list[str]",
    safety="gui-dialog",
    notes="Linux: portable-file-dialogs shells out to zenity/kdialog/qarma/matedialog.",
)
native(
    O,
    "showFolderDialog",
    args=[a("title", "str", False, pos=True), a("defaultPath", "path", False)],
    returns="str",
    safety="gui-dialog",
)
native(
    O,
    "showSaveDialog",
    args=[
        a("title", "str", False, pos=True),
        a("forceOverwrite", "bool", False),
        a("filters", "list[FileFilter]", False),
        a("defaultPath", "path", False),
    ],
    returns="str",
    safety="gui-dialog",
)
native(
    O,
    "showNotification",
    args=[a("title", "str"), a("content", "str"), a("icon", "str", False, pos=True)],
    safety="desktop-notification",
    errors=["NE_OS_INVNOTA"],
    notes="icon: INFO | WARNING | ERROR | QUESTION. Linux: notify-send via portable-file-dialogs.",
)
native(
    O,
    "showMessageBox",
    args=[
        a("title", "str"),
        a("content", "str"),
        a("choice", "str", False, pos=True),
        a("icon", "str", False, pos=True),
    ],
    returns="str",
    safety="gui-dialog",
    errors=["NE_OS_INVMSGA"],
    notes="Returns OK|CANCEL|YES|NO|ABORT|RETRY|IGNORE.",
)
native(
    O,
    "setTray",
    args=[
        a("icon", "str", False),
        a("menuItems", "list[TrayMenuItem]", False),
        a("useTemplateIcon", "bool", False),
    ],
    safety="desktop-tray",
    errors=["NE_OS_TRAYIER"],
    events=["trayMenuItemClicked"],
    notes="At most 50 menu items are used.",
)
native(
    O,
    "open",
    args=[a("url", "str")],
    safety="desktop-open",
    notes="Linux: xdg-open. Never run against the live session in tests.",
)
native(
    O,
    "getPath",
    args=[a("name", "str")],
    returns="str",
    errors=["NE_OS_INVKNPT"],
    notes="name: config|data|cache|documents|pictures|music|video|downloads|savedGames1|"
    "savedGames2|temp.",
)
native(O, "trashItem", args=[a("path", "path")], safety="desktop-trash", errors=["NE_OS_UNLTRAS"])

# ----------------------------------------------------------------- storage
S = "storage"
native(
    S,
    "setData",
    args=[a("key", "str"), a("data", "str | None")],
    safety="storage",
    errors=["NE_ST_INVSTKY", "NE_ST_STKEYWE", "NE_ST_STKEYRE"],
    notes="data=None (JSON null) removes the key; removing a missing key raises NE_ST_STKEYRE.",
)
native(
    S,
    "getData",
    args=[a("key", "str")],
    returns="str",
    safety="storage",
    errors=["NE_ST_INVSTKY", "NE_ST_NOSTKEX"],
)
native(
    S,
    "removeData",
    args=[a("key", "str")],
    safety="storage",
    errors=["NE_ST_INVSTKY", "NE_ST_STKEYRE"],
)
native(S, "getKeys", returns="list[str]", safety="storage", errors=["NE_ST_NOSTDIR"])
native(S, "clear", safety="storage")

# ------------------------------------------------------------------ events
native(
    "events",
    "broadcast",
    args=[a("event", "str"), a("data", "JSON", False, pos=True)],
    python_kind="handwritten",
    notes="Delivered to every app and extension connection, including the sender. Implemented "
    "on the EventBus (client.events.broadcast).",
)
entry(
    "events",
    "on",
    category="browser-only",
    route=None,
    python="on",
    python_kind="sdk-equivalent",
    notes="Browser CustomEvent listener. Python equivalent: client.events.on() subscribes to "
    "native events delivered over the extension connection.",
)
entry(
    "events",
    "off",
    category="browser-only",
    route=None,
    python="off",
    python_kind="sdk-equivalent",
    notes="Python equivalent: client.events.off().",
)
entry(
    "events",
    "dispatch",
    category="browser-only",
    route=None,
    python="dispatch",
    python_kind="sdk-equivalent",
    notes="Browser-local CustomEvent. Python equivalent: client.events.dispatch() delivers to "
    "local Python subscribers only (no wire traffic).",
)

# -------------------------------------------------------------- extensions
entry(
    "extensions",
    "dispatch",
    category="client-helper",
    route="extensions.dispatch",
    args=[a("extensionId", "str"), a("event", "str"), a("data", "JSON", False, pos=True)],
    wire=["extensions.getStats", "extensions.dispatch"],
    python_kind="handwritten",
    errors=["NE_EX_EXTNOTL", "NE_EX_EXTNOTC"],
    notes="Client checks extensions.getStats: not loaded -> NE_EX_EXTNOTL; connected -> native "
    "dispatch; loaded but not connected -> queued until extensionReady. The Python wrapper waits "
    "for extClientConnect within the call timeout instead of queueing indefinitely.",
)
native(
    "extensions",
    "broadcast",
    args=[a("event", "str"), a("data", "JSON", False, pos=True)],
    notes="Delivered to extension connections only.",
)
native("extensions", "getStats", returns="ExtensionStats")

# --------------------------------------------------------------- clipboard
K = "clipboard"
native(
    K,
    "getFormat",
    returns="str",
    safety="clipboard-read",
    notes="Native returns unknown|text|image|html; the client enum lacks html.",
)
native(K, "readText", returns="str", safety="clipboard-read")
native(
    K,
    "readImage",
    args=[a("format", "str", False, default="")],
    returns="ClipboardImage | None",
    decode="clipboard-image",
    python_kind="handwritten",
    safety="clipboard-read",
    notes="The format argument is client-side only: '' returns raw bytes, rgb/rgba/argb/bgra "
    "re-pack pixels using the shift fields. Not sent on the wire.",
)
native(K, "writeText", args=[a("data", "str")], safety="clipboard-write")
native(
    K,
    "writeImage",
    args=[a("image", "ClipboardImageInput")],
    data_shape="object:spread=image",
    python_kind="handwritten",
    safety="clipboard-write",
    notes="Native requires alphaMask and alphaShift in addition to the client .d.ts fields; data "
    "bytes are base64-encoded.",
)
native(K, "readHTML", returns="str", safety="clipboard-read", python="read_html")
native(K, "writeHTML", args=[a("data", "str")], safety="clipboard-write", python="write_html")
native(K, "clear", safety="clipboard-write")

# --------------------------------------------------------------- resources
R = "resources"
native(R, "getFiles", returns="list[str]")
native(R, "getStats", args=[a("path", "str")], returns="ResourceStats", errors=["NE_RS_NOPATHE"])
native(
    R,
    "extractFile",
    args=[a("path", "str"), a("destination", "path")],
    safety="fs-write",
    errors=["NE_RS_FILEXTF"],
)
native(
    R,
    "extractDirectory",
    args=[a("path", "str"), a("destination", "path")],
    safety="fs-write",
    errors=["NE_RS_DIREXTF"],
)
native(R, "readFile", args=[a("path", "str")], returns="str", errors=["NE_RS_NOPATHE"])
native(
    R,
    "readBinaryFile",
    args=[a("path", "str")],
    returns="bytes",
    decode="base64",
    errors=["NE_RS_NOPATHE"],
)

# ------------------------------------------------------------------ server
native(
    "server",
    "mount",
    args=[a("path", "str"), a("target", "path")],
    safety="runtime-state",
    errors=["NE_FS_NOPATHE", "NE_FS_NOTADIR", "NE_SR_MPINUSE"],
)
native(
    "server", "unmount", args=[a("path", "str")], safety="runtime-state", errors=["NE_SR_NOMTPTH"]
)
native("server", "getMounts", returns="dict[str, str]")

# --------------------------------------------------------------------- net
NET_OPTS = [
    a("timeout", "int", False, py="timeout_ms"),
    a("params", "dict[str, str]", False),
    a("headers", "dict[str, str]", False),
    a("auth", "NetAuth", False),
    a("body", "str", False),
    a("allowRedirects", "bool", False),
    a("encodePath", "bool", False),
    a("keepAlive", "bool", False),
    a("contentType", "str", False),
]
entry(
    "net",
    "request",
    category="native",
    route="net.request",
    args=[a("url", "str"), a("method", "str", False, default="GET"), *NET_OPTS],
    returns="NetResponse",
    python_kind="handwritten",
    safety="network",
    errors=["NE_NW_HTTPERR", "NE_NW_SSLCONN", "NE_NW_SSLLOAD", "NE_NW_SSLVERI", "NE_NW_SSLHOST"],
    notes="Client upper-cases method (default GET). Native reads params/headers as objects (the "
    "client .d.ts says arrays) and also reads body, allowRedirects and contentType. Response "
    "bodies are JSON strings; invalid UTF-8 is replaced, so binary bodies are lossy.",
)
for verb in ["get", "post", "put", "patch", "delete", "head", "options"]:
    entry(
        "net",
        verb,
        category="client-helper",
        route=None,
        args=[a("url", "str"), *NET_OPTS],
        returns="NetResponse",
        wire=["net.request"],
        python_kind="handwritten",
        safety="network",
        notes=f"request(url, '{verb.upper()}', options).",
    )

# ------------------------------------------------------------------ custom
native(
    "custom",
    "getMethods",
    returns="list[str]",
    notes="Stock v6.11.0 registers no custom methods (custom.add is commented out).",
)

# ----------------------------------------------------------------- updater
entry(
    "updater",
    "checkForUpdates",
    category="client-helper",
    route=None,
    args=[a("url", "str")],
    returns="UpdateManifest",
    wire=[],
    python_kind="handwritten",
    safety="network",
    errors=["NE_RT_NATRTER", "NE_UP_CUPDMER", "NE_UP_CUPDERR"],
    notes="Client uses browser fetch() and validates applicationId == NL_APPID, version, "
    "resourcesURL. Python reproduces this with a stdlib HTTP(S) fetch; the id comes from the "
    "config the SDK staged (directory mode) or native app.getConfig when unknown (ADR-009).",
)
entry(
    "updater",
    "install",
    category="client-helper",
    route=None,
    wire=["filesystem.writeBinaryFile", "filesystem.appendBinaryFile", "filesystem.move"],
    python_kind="handwritten",
    safety="fs-write",
    errors=["NE_UP_UPDNOUF", "NE_UP_UPDINER"],
    notes="Client fetches manifest.resourcesURL and writes NL_PATH/resources.neu with "
    "filesystem.writeBinaryFile. Python replaces the bundle the Application was started from "
    "(or app_path=) via a chunked .download file and filesystem.move; directory-mode apps raise "
    "UnsupportedError (ADR-009).",
)

# ------------------------------------------------------------------- init
entry(
    "init",
    "init",
    category="browser-only",
    route=None,
    export="init",
    python=None,
    python_kind="sdk-equivalent",
    status="sdk-equivalent",
    notes="Official client initialisation (WebSocket, globals, custom methods). Python uses "
    "AsyncClient.connect()/Extension.from_stdin(); frontends keep calling Neutralino.init().",
)

TYPES: dict[str, dict[str, str]] = {
    "MemoryAmount": {"total": "int", "available": "int"},
    "MemoryInfo": {"physical": "MemoryAmount", "virtual": "MemoryAmount"},
    "KernelInfo": {"variant": "str", "version": "str"},
    "OSInfo": {"name": "str", "description": "str", "version": "str"},
    "CPUInfo": {
        "vendor": "str",
        "model": "str",
        "frequency": "int",
        "architecture": "str",
        "logicalThreads": "int",
        "physicalCores": "int",
        "physicalUnits": "int",
    },
    "GPUInfo": {
        "id": "int",
        "deviceId": "str",
        "vendorId": "str",
        "vendor": "str",
        "dedicatedMemory": "int",
        "sharedMemory": "int",
    },
    "Resolution": {"width": "int", "height": "int"},
    "Display": {
        "id": "int",
        "resolution": "Resolution",
        "dpi": "float",
        "bpp": "int",
        "refreshRate": "float",
    },
    "Disk": {
        "id": "str",
        "vendor": "str",
        "model": "str",
        "serial": "str",
        "mountPoint": "str",
        "total": "int",
        "free": "int",
    },
    "MousePosition": {"x": "int", "y": "int"},
    "NetworkInterface": {"address": "str", "mac": "str", "isInternal": "bool", "family": "str"},
    "WindowSize": {
        "width": "int",
        "height": "int",
        "minWidth": "int",
        "minHeight": "int",
        "maxWidth": "int",
        "maxHeight": "int",
        "resizable": "bool",
    },
    "WindowPosition": {"x": "int", "y": "int"},
    "WindowMenuItem": {
        "id?": "str",
        "text": "str",
        "action?": "str",
        "shortcut?": "str",
        "isDisabled?": "bool",
        "isChecked?": "bool",
        "menuItems?": "list[WindowMenuItem]",
    },
    "WindowCreateOptions": {
        "title?": "str",
        "icon?": "str",
        "fullScreen?": "bool",
        "alwaysOnTop?": "bool",
        "enableInspector?": "bool",
        "borderless?": "bool",
        "maximize?": "bool",
        "hidden?": "bool",
        "maximizable?": "bool",
        "useSavedState?": "bool",
        "exitProcessOnClose?": "bool",
        "extendUserAgentWith?": "str",
        "injectGlobals?": "bool",
        "injectClientLibrary?": "bool",
        "injectScript?": "str",
        "processArgs?": "str",
        "width?": "int",
        "height?": "int",
        "minWidth?": "int",
        "minHeight?": "int",
        "maxWidth?": "int",
        "maxHeight?": "int",
        "resizable?": "bool",
        "x?": "int",
        "y?": "int",
        "center?": "bool",
    },
    "Watcher": {"id": "int", "path": "str"},
    "OpenedFileInfo": {"id": "int", "eof": "bool", "pos": "int", "lastRead": "int"},
    "DirectoryEntry": {"entry": "str", "path": "str", "type": "str"},
    "Stats": {
        "size": "int",
        "isFile": "bool",
        "isDirectory": "bool",
        "createdAt": "int",
        "modifiedAt": "int",
    },
    "PathParts": {
        "rootName": "str",
        "rootDirectory": "str",
        "rootPath": "str",
        "relativePath": "str",
        "parentPath": "str",
        "filename": "str",
        "stem": "str",
        "extension": "str",
    },
    "Permissions": {
        k: "bool"
        for k in [
            "all",
            "ownerAll",
            "ownerRead",
            "ownerWrite",
            "ownerExec",
            "groupAll",
            "groupRead",
            "groupWrite",
            "groupExec",
            "othersAll",
            "othersRead",
            "othersWrite",
            "othersExec",
        ]
    },
    "PermissionsInput": {
        f"{k}?": "bool"
        for k in [
            "all",
            "ownerAll",
            "ownerRead",
            "ownerWrite",
            "ownerExec",
            "groupAll",
            "groupRead",
            "groupWrite",
            "groupExec",
            "othersAll",
            "othersRead",
            "othersWrite",
            "othersExec",
        ]
    },
    "ExecCommandResult": {"pid": "int", "stdOut": "str", "stdErr": "str", "exitCode": "int"},
    "SpawnedProcess": {"id": "int", "pid": "int"},
    "LocaleInfo": {"locale": "str", "language": "str", "region": "str"},
    "FileFilter": {"name": "str", "extensions": "list[str]"},
    "TrayMenuItem": {"id?": "str", "text": "str", "isDisabled?": "bool", "isChecked?": "bool"},
    "ExtensionStats": {"loaded": "list[str]", "connected": "list[str]"},
    "ClipboardImage": {
        "width": "int",
        "height": "int",
        "bpp": "int",
        "bpr": "int",
        "redMask": "int",
        "greenMask": "int",
        "blueMask": "int",
        "alphaMask": "int",
        "redShift": "int",
        "greenShift": "int",
        "blueShift": "int",
        "alphaShift": "int",
        "data": "bytes",
    },
    "ClipboardImageInput": {
        "width": "int",
        "height": "int",
        "bpp": "int",
        "bpr": "int",
        "redMask": "int",
        "greenMask": "int",
        "blueMask": "int",
        "alphaMask": "int",
        "redShift": "int",
        "greenShift": "int",
        "blueShift": "int",
        "alphaShift": "int",
        "data": "bytes",
    },
    "ResourceStats": {"size": "int", "isFile": "bool", "isDirectory": "bool"},
    "NetAuth": {"username": "str", "password": "str"},
    "NetResponse": {
        "status": "int",
        "statusText": "str",
        "body": "str",
        "headers": "dict[str, str]",
        "cookies": "str",
        "contentType": "str",
        "location": "str",
        "version": "str",
    },
    "UpdateManifest": {"applicationId": "str", "version": "str", "resourcesURL": "str"},
}


def render() -> str:
    ids = [e["id"] for e in entries]
    assert len(ids) == len(set(ids)), "duplicate inventory ids"
    doc = {
        "schema_version": 1,
        "upstream": {"core": "v6.11.0", "client": "v6.11.0"},
        "source": "tools/inventory/author_inventory.py",
        "categories": {
            "native": "Native route; the official client sends one call with the same arguments.",
            "client-helper": "Client export with logic beyond one native call (transforms, "
            "multiple calls, fetch, process spawn).",
            "browser-only": "Client export that only touches the DOM/browser; no native call.",
        },
        "statuses": {
            "wrapped": "Typed Python wrapper exists.",
            "sdk-equivalent": "No 1:1 wrapper; a documented SDK feature provides the behaviour.",
            "js-only": "Must stay in the frontend; documented JS path.",
            "unsupported": "Not available from Python; reason in notes.",
        },
        "types": TYPES,
        "entries": sorted(entries, key=lambda e: e["id"]),
    }
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="compare, do not write")
    ap.add_argument("--out", type=Path, default=OUT, help="inventory file to write or check")
    args = ap.parse_args()
    text = render()
    out: Path = args.out
    if args.check:
        if not out.exists() or out.read_text(encoding="utf-8") != text:
            print(
                f"{out.name} drifted from tools/inventory/author_inventory.py "
                "(regenerate it with the author script; do not hand-edit the JSON)",
                file=sys.stderr,
            )
            return 1
        print("api inventory matches its author script")
        return 0
    out.write_text(text, encoding="utf-8", newline="\n")
    cats: dict[str, int] = {}
    for e in entries:
        cats[e["category"]] = cats.get(e["category"], 0) + 1
    print(f"entries={len(entries)} {cats}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
