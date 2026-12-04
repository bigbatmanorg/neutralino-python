# Permissions, windows and modes

## One policy for page and Python (ADR-006, ADR-017)

The runtime has one `nativeAllowList`/`nativeBlockList`/`commandAllowList`/`filesystemScopes`
policy. It applies to the page and to the Python extension connection alike. It is not an
independent sandbox for Python.

- No config and no `native_allow_list=`: the SDK minimum only (`app.broadcast`, `app.exit`,
  `extensions.dispatch`, `extensions.getStats`). Python's own calls need their routes too.
- `native_allow_list=[...]` adds routes to that minimum; `"*"` allows everything (upstream default).
- A config that sets its own lists is used as written; it must still allow `extensions.getStats` and
  `app.broadcast` (start-up fails otherwise) and should allow `extensions.dispatch` (a warning is
  logged if blocked).
- UI apps: `profile="restricted" | "trusted" | "custom"` (neutralino-ui). A fixed profile together with
  `native_allow_list=` is refused.
- Least privilege in practice: list exactly the routes the code calls
  (the packaged `file-manager` example (`app.py`) and `examples/monitor/app.py` do this), keep privileged work in
  exposed Python functions that validate their inputs, add `filesystemScopes` for files, and give every
  page a restrictive Content-Security-Policy.
- `filesystemScopes`: `{"<folder>": "read" | "write" | "read-write"}` (exactly these values; others are refused
  by the SDK). Keys may use `${NL_PATH}`, `${NL_OSHOMEPATH}` ...; no globs, a scope covers the folder and
  everything below. Outside every scope `filesystem.*` fails with `NE_FS_SCOPERR` for the page and Python. A
  `ui` app passes it as `ui.Application(..., profile="custom", native_allow_list=[...],
  config={"filesystemScopes": {str(root): "read-write"}})`.

## Windows

- `app.windows.create(...)` starts one extra owned runtime per window and works only while the
  application runs; windows still being created at shutdown are stopped too.
- `window.*` calls wait for the window to exist (ADR-011/012). For an `Extension` the readiness gate
  uses `app.getConfig`; if that is blocked the connect succeeds with a warning and window calls wait
  for a window event (pass `window_ready=True` outside window mode).
- `remember_geometry=True` (UI) polls size/position/maximized once per second (changes in the last
  second before the user closes can be lost), restores them at start through the window config, adds four
  `window.*` routes to the allow list, and does not move a window back from a disconnected monitor.
- Frameless, always-on-top and multi-window features: see `examples/native/borderless.py`,
  `always_on_top.py`, `multi_window.py`, `states.py` (window-manager features need a real window manager;
  a bare Xvfb reports only show/hide).

## Modes

Window mode is the default and the only one the SDK picks. Browser and chrome modes serve the token to
whoever asks first; cloud mode binds every network interface (a warning is logged, the SDK never selects
it). The runtime's HTTP server does not normalise paths (ADR-016): any local process that finds the port
can read the user's files while the app runs. Treat other local users as trusted.

## Refused configuration

`tokenSecurity` other than `"one-time"`; runtime arguments `--path`, `--config-file`, `--res-mode`,
`--document-root`, `--enable-server`, `--enable-native-api`, `--enable-extensions`, `--export-auth-info`,
`--mode`; `dataLocation` other than `"app"`; `storageLocation: "app"`; `null` for `modes`, `cli`,
`logging`, `globalVariables`. All raise `ValidationError`.
