"""neutralino.config.json handling for SDK-launched runtimes.

The SDK never rewrites a user's config file. It loads it (or a generated
default), keeps every key it does not need to touch - unknown keys included -
and writes the result into the private instance directory. Only the keys in
:data:`REQUIRED` are forced (ADR-004); a few defaults are added only when the
user did not set them (:data:`DEFAULTS_IF_UNSET`).
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import re
import stat
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, cast

from .errors import ValidationError

__all__ = [
    "BUNDLE_EXTENSION_ID",
    "CONFIG_FILE",
    "DEFAULTS_IF_UNSET",
    "MODES",
    "PAGE_RPC_METHODS",
    "REQUIRED",
    "REQUIRED_NATIVE_METHODS",
    "RESERVED_WINDOW_OPTIONS",
    "SDK_NATIVE_ALLOW_LIST",
    "blocked_page_rpc_methods",
    "build_instance_config",
    "bundle_config",
    "check_bundle_config",
    "check_permissions",
    "check_url",
    "derive_application_id",
    "effective_settings",
    "load_config",
    "parse_config_bytes",
    "routes_not_allowed",
]

log = logging.getLogger("neutralino.config")

CONFIG_FILE = "neutralino.config.json"
# Extension id baked into bundles made by `neutralino build --bundle` and used
# by default for Application(resources="x.neu") (ADR-015): in bundle mode the
# runtime reads its config from inside the bundle, so the id cannot be random.
BUNDLE_EXTENSION_ID = "org.neutralinopython.backend"
MODES = ("window", "browser", "cloud", "chrome")
MAX_CONFIG_BYTES = 4 * 1024 * 1024
LEGACY_APPLICATION_ID = "org.neutralinopython.app"

REQUIRED: dict[str, Any] = {
    "enableServer": True,
    "enableNativeAPI": True,
    "enableExtensions": True,
    "exportAuthInfo": True,
}
DEFAULTS_IF_UNSET: dict[str, Any] = {
    "port": 0,
    "defaultMode": "window",
    "tokenSecurity": "one-time",
    "storageLocation": "system",
    "url": "/",
}
# Native routes the SDK itself uses on every session (readiness probe, RPC).
REQUIRED_NATIVE_METHODS = ("extensions.getStats", "app.broadcast")
# Routes the page companion uses to reach Python; blocking them disables
# page -> Python RPC (a warning, since an app may not use that direction).
PAGE_RPC_METHODS = ("extensions.dispatch", "extensions.getStats")
# Least-privilege default nativeAllowList for an application that sets no
# list of its own (independent audit A04, ADR-017 amended): RPC in both
# directions, the official client's extension readiness, and app.exit (the
# SDK's graceful stop on Windows, ADR-005). Everything else is an explicit
# opt-in: Application(native_allow_list=[...]) or a list in the config.
SDK_NATIVE_ALLOW_LIST = ("app.broadcast", "app.exit", "extensions.dispatch", "extensions.getStats")
_ROUTE_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*\.(\*|[A-Za-z][A-Za-z0-9]*)")

# Keys the runtime reads per mode (settings::getOptionForCurrentMode at the
# pinned v6.11.0): a mode-level value replaces the top-level one unless null.
PER_MODE_KEYS = (
    "commandAllowList",
    "dataLocation",
    "documentRoot",
    "enableExtensions",
    "enableNativeAPI",
    "enableServer",
    "exportAuthInfo",
    "extensions",
    "filesystemScopes",
    "globalVariables",
    "injectScript",
    "logging",
    "nativeAllowList",
    "nativeBlockList",
    "port",
    "serverHeaders",
    "singlePageServe",
    "storageLocation",
    "systemEnvs",
    "tokenSecurity",
    "url",
)
# window_options/title/width/height go to modes.window; settings that are not
# window appearance must not ride along (they would override the checked
# top-level value for window mode). injectScript is a window option.
RESERVED_WINDOW_OPTIONS = frozenset(PER_MODE_KEYS) - {"injectScript"}

_STR, _INT, _BOOL, _DICT, _LIST = "str", "int", "bool", "dict", "list"
_STR_LIST, _EXTENSIONS, _PORT, _STR_DICT = "str_list", "extensions", "port", "str_dict"
# upstream auth/permission.cpp reads exactly these and ignores other values
# (which then deny every path)
_SCOPES = 'path -> "read", "write" or "read-write"'
SCOPE_PERMISSIONS = frozenset({"read", "write", "read-write"})
# Known settings (pinned schema contracts/upstream/neutralino.config.schema.json
# plus the keys the pinned sources read). Unknown keys are kept unchecked.
_SCHEMA: dict[str, str] = {
    "applicationId": _STR,
    "version": _STR,
    "defaultMode": _STR,
    "port": _PORT,
    "url": _STR,
    "documentRoot": _STR,
    "enableServer": _BOOL,
    "enableNativeAPI": _BOOL,
    "enableExtensions": _BOOL,
    "exportAuthInfo": _BOOL,
    "tokenSecurity": _STR,
    "nativeAllowList": _STR_LIST,
    "nativeBlockList": _STR_LIST,
    "commandAllowList": _STR_LIST,
    "extensions": _EXTENSIONS,
    "modes": _DICT,
    "cli": _DICT,
    "logging": _DICT,
    "globalVariables": _DICT,
    "filesystemScopes": _SCOPES,
    "serverHeaders": _STR_DICT,
    "dataLocation": _STR,
    "storageLocation": _STR,
    "singlePageServe": _BOOL,
    "systemEnvs": _DICT,
    "tryFallbackModes": _BOOL,
    "injectScript": _STR,
}
_LOGGING_SCHEMA = {"enabled": _BOOL, "writeToLogFile": _BOOL, "format": _STR}
_WINDOW_SCHEMA: dict[str, str] = {
    "title": _STR,
    "icon": _STR,
    "extendUserAgentWith": _STR,
    "injectScript": _STR,
    **dict.fromkeys(
        ("width", "height", "minWidth", "minHeight", "maxWidth", "maxHeight", "x", "y"), _INT
    ),
    **dict.fromkeys(
        (
            "fullScreen",
            "alwaysOnTop",
            "enableInspector",
            "openInspectorOnStartup",
            "borderless",
            "maximize",
            "hidden",
            "resizable",
            "maximizable",
            "center",
            "transparent",
            "skipTaskbar",
            "exitProcessOnClose",
            "useSavedState",
            "injectGlobals",
            "injectClientLibrary",
        ),
        _BOOL,
    ),
}
# Window settings the runtime accepts on its command line (settings.cpp
# cliMappings); used for bundled apps, whose config is fixed at build time.
WINDOW_CLI_FLAGS: dict[str, str] = {
    key: "--window-" + re.sub(r"([A-Z])", lambda m: "-" + m.group(1).lower(), key)
    for key in (
        "title", "width", "height", "minWidth", "minHeight", "maxWidth", "maxHeight", "x", "y",
        "fullScreen", "alwaysOnTop", "enableInspector", "openInspectorOnStartup", "borderless",
        "maximize", "hidden", "resizable", "maximizable", "center", "transparent", "skipTaskbar",
        "exitProcessOnClose", "useSavedState", "icon", "extendUserAgentWith", "injectGlobals",
        "injectClientLibrary", "injectScript",
    )
}  # fmt: skip
_CHROME_SCHEMA = {"width": _INT, "height": _INT, "args": _STR, "browserBinary": _STR}


def _reject_constant(name: str) -> Any:
    raise ValidationError(f"{name} is not valid JSON (non-finite numbers are not allowed)")


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise ValidationError(f"duplicate key {k!r} in the config")
        out[k] = v
    return out


def parse_config_bytes(raw: bytes, where: str = "config") -> dict[str, Any]:
    """Parse config JSON strictly: UTF-8, one object, no NaN/Infinity, no
    duplicate keys, bounded size. Unknown keys are kept."""
    if len(raw) > MAX_CONFIG_BYTES:
        raise ValidationError(f"{where} is larger than {MAX_CONFIG_BYTES} bytes")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as e:
        raise ValidationError(f"{where} is not valid UTF-8: {e}") from None
    try:
        data: Any = json.loads(
            text, parse_constant=_reject_constant, object_pairs_hook=_no_duplicates
        )
    except ValidationError as e:
        raise ValidationError(f"{where}: {e}") from None
    except (ValueError, RecursionError) as e:
        raise ValidationError(f"{where} is not valid JSON: {e}") from None
    if not isinstance(data, dict):
        raise ValidationError(f"{where} must contain a JSON object")
    return cast(dict[str, Any], data)


def load_config(path: str | os.PathLike[str]) -> dict[str, Any]:
    """Read a config file strictly (regular UTF-8 JSON object file, bounded
    read: never more than :data:`MAX_CONFIG_BYTES` + 1 bytes)."""
    p = Path(path)
    try:
        with p.open("rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                raise ValidationError(f"{p} is not a regular file")
            raw = f.read(MAX_CONFIG_BYTES + 1)
    except FileNotFoundError:
        raise ValidationError(f"config file {p} not found") from None
    except IsADirectoryError:
        raise ValidationError(f"{p} is not a regular file") from None
    except PermissionError as e:
        raise ValidationError(f"cannot read {p}: {e.strerror}") from None
    return parse_config_bytes(raw, str(p))


def derive_application_id(project: str | os.PathLike[str]) -> str:
    """A stable applicationId for one project location (independent audit A17).

    Code-only applications that set no ``applicationId`` used to share
    ``org.neutralinopython.app`` and with it the runtime's per-user storage
    and data directory. The derived id is stable for one project path and
    differs between projects; set ``applicationId`` in the config to keep it
    stable when the project moves (and to keep data stored under the old id,
    set it to ``org.neutralinopython.app``).
    """
    digest = hashlib.sha256(os.fsencode(Path(project).resolve())).hexdigest()[:12]
    return f"{LEGACY_APPLICATION_ID}.p{digest}"


def _type_ok(value: Any, kind: str) -> bool:
    if kind == _STR:
        return isinstance(value, str)
    if kind == _BOOL:
        return isinstance(value, bool)
    if kind == _INT:
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == _PORT:
        return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 65535
    if kind == _DICT:
        return isinstance(value, dict)
    if kind == _LIST:
        return isinstance(value, list)
    if kind == _STR_LIST:
        return isinstance(value, list) and all(isinstance(x, str) for x in cast(list[Any], value))
    if kind == _STR_DICT:
        return isinstance(value, dict) and all(
            isinstance(x, str) for x in cast(dict[str, Any], value).values()
        )
    if kind == _SCOPES:
        return isinstance(value, dict) and all(
            isinstance(x, str) and x in SCOPE_PERMISSIONS
            for x in cast(dict[str, Any], value).values()
        )
    if kind == _EXTENSIONS:
        if not isinstance(value, list):
            return False
        for item in cast(list[Any], value):
            if not isinstance(item, dict) or not isinstance(
                cast(dict[str, Any], item).get("id"), str
            ):
                return False
        return True
    raise AssertionError(kind)


def _check_schema(cfg: Mapping[str, Any], schema: Mapping[str, str], where: str) -> None:
    for key, kind in schema.items():
        if key not in cfg:
            continue
        value = cfg[key]
        if value is None:
            raise ValidationError(
                f"{where}.{key} is null; remove the key instead (the runtime would fall back "
                "to another value than the one the SDK checked)"
            )
        if not _type_ok(value, kind):
            raise ValidationError(f"{where}.{key} has the wrong type or range (expected {kind})")


def _check_types(cfg: Mapping[str, Any], where: str) -> None:
    _check_schema(cfg, _SCHEMA, where)
    logging_cfg = cfg.get("logging")
    if isinstance(logging_cfg, dict):
        _check_schema(cast(dict[str, Any], logging_cfg), _LOGGING_SCHEMA, f"{where}.logging")
    mode = cfg.get("defaultMode")
    if mode is not None and mode not in MODES:
        raise ValidationError(f"{where}.defaultMode must be one of {MODES}")


def _check_modes(cfg: Mapping[str, Any]) -> None:
    modes = cast(dict[str, Any], cfg.get("modes") or {})
    for m, mcfg in modes.items():
        if m not in MODES:
            continue  # unknown future mode: kept as written
        if not isinstance(mcfg, dict):
            raise ValidationError(f"config.modes.{m} must be an object")
        mode_cfg = cast(dict[str, Any], mcfg)
        _check_types(mode_cfg, f"config.modes.{m}")
        if m == "window":
            _check_schema(mode_cfg, _WINDOW_SCHEMA, "config.modes.window")
        elif m == "chrome":
            _check_schema(mode_cfg, _CHROME_SCHEMA, "config.modes.chrome")


def _method_allowed(method: str, cfg: Mapping[str, Any]) -> bool:
    module = method.split(".", 1)[0]
    block = cfg.get("nativeBlockList")
    allow = cfg.get("nativeAllowList")
    if block is not None:  # upstream checks the block list first, exclusively
        entries = cast(list[str], block)
        return method not in entries and f"{module}.*" not in entries
    if allow is not None:
        entries = cast(list[str], allow)
        return method in entries or f"{module}.*" in entries
    return True


def effective_settings(cfg: Mapping[str, Any], mode: str) -> dict[str, Any]:
    """The settings the runtime uses in ``mode``: the top-level config with
    the non-null mode-level values on top (getOptionForCurrentMode)."""
    effective = dict(cfg)
    modes = cast(dict[str, Any], cfg.get("modes") or {})
    for k, v in cast(dict[str, Any], modes.get(mode) or {}).items():
        if v is not None:
            effective[k] = v
    return effective


def routes_not_allowed(
    cfg: Mapping[str, Any], mode: str, routes: Sequence[str] | str | None
) -> list[str]:
    """Routes from ``native_allow_list`` the effective config does not allow
    (``"*"`` means every route, so an allow or block list refuses it)."""
    effective = effective_settings(cfg, mode)
    if routes is None:
        return []
    if routes == "*":
        limited = "nativeAllowList" in effective or "nativeBlockList" in effective
        return ["*"] if limited else []
    out: list[str] = []
    for r in routes:
        module = r.split(".", 1)[0]
        if r.endswith(".*"):
            block = cast(list[str], effective.get("nativeBlockList") or [])
            allow = effective.get("nativeAllowList")
            ok = f"{module}.*" not in block and not any(b.startswith(module + ".") for b in block)
            if "nativeBlockList" not in effective:
                ok = allow is None or f"{module}.*" in cast(list[str], allow)
            if not ok:
                out.append(r)
        elif not _method_allowed(r, effective):
            out.append(r)
    return out


def check_permissions(cfg: Mapping[str, Any], mode: str) -> list[str]:
    """Return SDK-required native methods the effective config would block."""
    effective = effective_settings(cfg, mode)
    return [m for m in REQUIRED_NATIVE_METHODS if not _method_allowed(m, effective)]


def blocked_page_rpc_methods(cfg: Mapping[str, Any], mode: str) -> list[str]:
    """Routes the page companion needs that the effective config blocks."""
    effective = effective_settings(cfg, mode)
    return [m for m in PAGE_RPC_METHODS if not _method_allowed(m, effective)]


def check_url(url: Any, where: str, allow_remote: bool) -> None:
    if not isinstance(url, str):
        raise ValidationError(f"{where} url must be a string")
    if allow_remote:
        return
    # Only a path on the runtime's own server: the runtime prefixes its own
    # origin to it. Anything else (another origin, file:, javascript:, a
    # protocol-relative or backslash URL) would give that page the native API.
    if (
        not url.startswith("/")
        or url.startswith("//")
        or "\\" in url
        or any(ord(c) < 0x20 for c in url)
    ):
        raise ValidationError(
            f"{where} url {url!r} is not a path on the app's own server. Pages from another "
            "origin would get the native API; pass allow_remote_url=True only for a trusted "
            "dev server (independent audit A04)."
        )


def _check_isolation(eff: Mapping[str, Any], where: str) -> None:
    """Refuse effective settings that break the private instance directory
    or hand out the token (spec 08, ADR-016)."""
    data = eff.get("dataLocation")
    if data is not None and data != "app":
        raise ValidationError(
            f"{where}.dataLocation={data!r} is not supported for SDK-launched runtimes: the "
            "auth token would be exported to a shared directory outside the private instance "
            'root. Remove it (the SDK keeps "app").'
        )
    token = eff.get("tokenSecurity")
    if token is not None and token != "one-time":  # noqa: S105 - a mode name, not a secret
        # Upstream (authbasic.cpp) defaults to "one-time" when unset and treats
        # every other value as "none": the token is then served to any local
        # process, at any time.
        raise ValidationError(
            f"{where}.tokenSecurity={token!r} is not supported for SDK-launched runtimes: the "
            "runtime would hand its access token to any local process that asks "
            '(ADR-016). Remove it (the SDK keeps "one-time").'
        )
    if eff.get("storageLocation") == "app":
        raise ValidationError(
            f'{where}.storageLocation="app" would store Neutralino.storage data inside the '
            "SDK's private instance directory, which is deleted at shutdown. Use "
            '"system" (the SDK default) or keep data in Python.'
        )


def _check_effective(
    cfg: Mapping[str, Any], extension_id: str, *, allow_remote_url: bool, launch_mode: str
) -> None:
    """Validate what the runtime will actually use, in every mode (a mode
    can be selected by tryFallbackModes or by a managed window)."""
    for m in MODES:
        eff = effective_settings(cfg, m)
        where = "config" if m == launch_mode else f"config (effective in {m} mode)"
        for key, value in REQUIRED.items():
            if eff.get(key) is not value:
                raise ValidationError(f"{where}.{key} must be {value} for SDK-launched runtimes")
        _check_isolation(eff, where)
        check_url(eff.get("url", "/"), where, allow_remote_url)
        exts = cast(list[dict[str, Any]], eff.get("extensions") or [])
        if not any(e.get("id") == extension_id for e in exts):
            raise ValidationError(f"{where}.extensions does not list the SDK backend")
    blocked = check_permissions(cfg, launch_mode)
    if blocked:
        raise ValidationError(
            "the config's nativeAllowList/nativeBlockList blocks native methods the SDK "
            f"needs: {blocked} (ADR-006)"
        )


def _has_user_lists(cfg: Mapping[str, Any]) -> bool:
    scopes: list[Mapping[str, Any]] = [cfg]
    modes = cfg.get("modes")
    if isinstance(modes, dict):
        scopes += [
            cast(dict[str, Any], v)
            for k, v in cast(dict[str, Any], modes).items()
            if k in MODES and isinstance(v, dict)
        ]
    return any(k in s for s in scopes for k in ("nativeAllowList", "nativeBlockList"))


def _apply_native_policy(
    cfg: dict[str, Any], native_allow_list: Sequence[str] | str | None
) -> None:
    if native_allow_list is not None and _has_user_lists(cfg):
        raise ValidationError(
            "the config already sets nativeAllowList/nativeBlockList; set the native "
            "permissions in one place (the config or native_allow_list=), not both"
        )
    if native_allow_list == "*":
        log.info("native_allow_list='*': every page gets the full native API (ADR-017)")
        return
    if isinstance(native_allow_list, str):
        raise ValidationError("native_allow_list must be '*' or a list of routes")
    if native_allow_list is None and _has_user_lists(cfg):
        return  # the user's own lists, kept as written
    extra = list(native_allow_list or [])
    for route in extra:
        if not isinstance(route, str) or not _ROUTE_RE.fullmatch(route):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValidationError(
                f"native_allow_list entry {route!r} is not a route like 'computer.getArch' "
                "or 'computer.*'"
            )
    cfg["nativeAllowList"] = sorted({*SDK_NATIVE_ALLOW_LIST, *extra})


def build_instance_config(
    base: Mapping[str, Any] | None,
    *,
    extension_id: str,
    resources_mount: str | None,
    mode: str | None = None,
    window: Mapping[str, Any] | None = None,
    global_variables: Mapping[str, Any] | None = None,
    url: str | None = None,
    native_allow_list: Sequence[str] | str | None = None,
    allow_remote_url: bool = False,
    default_application_id: str | None = None,
) -> dict[str, Any]:
    """Return the config written into the private instance directory.

    Every override is applied first; then the *effective* settings of every
    mode are validated (independent audit A02). ``base`` is never modified
    and unknown keys are preserved verbatim.

    ``native_allow_list``: ``None`` keeps the config's own lists, or, when it
    has none, sets :data:`SDK_NATIVE_ALLOW_LIST` (least privilege, A04); a
    list of routes is added to that minimum; ``"*"`` keeps upstream's
    everything-allowed behaviour (explicit opt-in).
    """
    cfg: dict[str, Any] = copy.deepcopy(dict(base)) if base else {}
    _check_types(cfg, "config")
    _check_modes(cfg)
    if window:
        reserved = sorted(set(window) & RESERVED_WINDOW_OPTIONS)
        if reserved:
            raise ValidationError(
                f"window option(s) {reserved} are not window settings: they would override the "
                "checked top-level value in window mode. Set them in the config instead."
            )
    for key, value in DEFAULTS_IF_UNSET.items():
        cfg.setdefault(key, value)
    if mode is not None:
        if mode not in MODES:
            raise ValidationError(f"mode must be one of {MODES}")
        cfg["defaultMode"] = mode
    cfg.setdefault("applicationId", default_application_id or LEGACY_APPLICATION_ID)
    if not re.fullmatch(r"[\w.]+", str(cfg["applicationId"])):
        raise ValidationError("applicationId may only contain letters, digits, _ and .")
    _apply_native_policy(cfg, native_allow_list)
    cfg.update(REQUIRED)
    logging_cfg = cast(dict[str, Any], cfg.setdefault("logging", {}))
    logging_cfg.setdefault("enabled", True)
    logging_cfg.setdefault("writeToLogFile", False)
    if resources_mount is not None:
        cfg["documentRoot"] = resources_mount
        cli = cast(dict[str, Any], cfg.setdefault("cli", {}))
        cli["resourcesPath"] = resources_mount
    if url is not None:
        cfg["url"] = url
    _add_sdk_entries(cfg, extension_id, global_variables, always=True)
    modes = cast(dict[str, Any], cfg.setdefault("modes", {}))
    if window:
        wcfg = cast(dict[str, Any], modes.setdefault("window", {}))
        for k, v in window.items():
            if v is not None:
                wcfg[k] = v
        _check_schema(wcfg, _WINDOW_SCHEMA, "window option")
    for m, mcfg in list(modes.items()):
        if m not in MODES:
            continue
        mode_cfg = cast(dict[str, Any], mcfg)
        # Mode-level values replace top-level ones upstream
        # (settings::getOptionForCurrentMode); keep them consistent.
        mode_cfg.update(REQUIRED)
        _add_sdk_entries(mode_cfg, extension_id, global_variables, always=False)
        if resources_mount is not None and "documentRoot" in mode_cfg:
            mode_cfg["documentRoot"] = resources_mount
        if url is not None and "url" in mode_cfg:
            mode_cfg["url"] = url
    _check_effective(
        cfg, extension_id, allow_remote_url=allow_remote_url, launch_mode=cfg["defaultMode"]
    )
    if allow_remote_url and not str(cfg.get("url", "/")).startswith("/"):
        log.warning(
            "allow_remote_url: the page %r is not served by the runtime and gets the native "
            "API the config allows; use it only for a trusted local dev server",
            cfg["url"],
        )
    if cfg["defaultMode"] == "cloud":
        log.warning(
            "cloud mode: the runtime binds its server to 0.0.0.0 (all interfaces) and serves "
            "the page and its token to the network (neuserver.cpp); use window or browser mode "
            "unless that is intended"
        )
    return cfg


def check_bundle_config(
    cfg: Mapping[str, Any], extension_id: str, *, allow_remote_url: bool = False
) -> None:
    """Validate a config read from inside a ``resources.neu`` bundle, as is
    (the runtime uses it unchanged in bundle mode, ADR-015 amended)."""
    _check_types(cfg, "bundled config")
    _check_modes(cfg)
    try:
        _check_effective(
            cfg,
            extension_id,
            allow_remote_url=allow_remote_url,
            launch_mode=str(cfg.get("defaultMode") or "window"),
        )
    except ValidationError as e:
        raise ValidationError(f"bundled neutralino.config.json: {e}") from None


def _add_sdk_entries(
    cfg: dict[str, Any],
    extension_id: str,
    global_variables: Mapping[str, Any] | None,
    *,
    always: bool,
) -> None:
    """List the SDK backend's extension id and add its globals.

    The runtime reads ``extensions`` and ``globalVariables`` per mode, and a
    mode-level value replaces the top-level one, so a mode that sets either
    key gets the SDK entries too (``always`` is for the top level).
    """
    if always or "extensions" in cfg:
        exts: list[Any] = [
            e
            for e in cast(list[Any], cfg.get("extensions") or [])
            if not (isinstance(e, dict) and cast(dict[str, Any], e).get("id") == extension_id)
        ]
        exts.append({"id": extension_id})
        cfg["extensions"] = exts
    if global_variables and (always or "globalVariables" in cfg):
        gv = cast(dict[str, Any], cfg.get("globalVariables") or {})
        gv.update(global_variables)
        cfg["globalVariables"] = gv


def bundle_config(
    base: Mapping[str, Any] | None,
    extension_id: str = BUNDLE_EXTENSION_ID,
    *,
    native_allow_list: Sequence[str] | str | None = None,
    default_application_id: str | None = None,
) -> dict[str, Any]:
    """The config to pack into resources.neu for an SDK backend (ADR-015).

    Same rules as :func:`build_instance_config` (unknown keys kept, required
    flags forced, the backend's extension id listed, ``PYTHON_EXTENSION_ID``
    global, least-privilege native default), but the resources stay where the
    bundle has them.
    """
    return build_instance_config(
        base,
        extension_id=extension_id,
        resources_mount=None,
        global_variables={"PYTHON_EXTENSION_ID": extension_id},
        native_allow_list=native_allow_list,
        default_application_id=default_application_id,
    )
