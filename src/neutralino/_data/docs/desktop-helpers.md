# Desktop helpers (`neutralino.ui`)

Per-application directories, an atomic JSON settings file, optional window
geometry persistence and validated wrappers over the stock runtime's native
dialogs, notifications, clipboard and `os.open`. The helpers call the existing
native API (`app.native.os`, `app.native.clipboard`, `app.native.window`). They
add argument validation and clearer permission errors; they do not add native
features of their own.

```python
from neutralino import ui

app = ui.Application(
    title="Inventory",
    app_id="org.example.inventory",
    remember_geometry=True,
    native_allow_list=ui.desktop_routes("open_file", "clipboard_text", "open_url"),
)
app.settings.set("theme", "dark")


def pick() -> None:  # sync callback: runs on a worker thread
    path = app.open_file("Open image", filters=[("Images", ["png", "jpg"])])
    if path is not None:
        app.settings.update(last_file=path)
```

## API

On both `ui.Application` (blocking) and `ui.AsyncApplication` (async):

| Member | Description |
| --- | --- |
| `Application(..., app_id: str \| None = None, remember_geometry: bool = False, ...)` | New keyword arguments of both facades. |
| `app.app_id: str` | The id used for the directories (see below). |
| `app.paths: AppPaths` | Per-application directories. |
| `app.settings: Settings` | `paths.config_dir / "settings.json"`, created on first use; the file path is `app.settings.path`. |
| `app.remember_geometry: bool` | True if geometry persistence is on. |
| `app.desktop: DesktopHelpers` | The async helpers. Use these in async callbacks of the blocking facade. |

Native helpers. On `AsyncApplication` they are coroutines. On `Application`
they block, and they raise `RuntimeError` when called on the event-loop thread
(async callbacks); use `await app.desktop.<name>(...)` there. Before `start()`
they raise `StartupError`.

| Helper | Native route | Result |
| --- | --- | --- |
| `open_file(title=None, *, filters=None, multiple=False, default_path=None)` | `os.showOpenDialog` | A path, or `None` if cancelled. With `multiple=True`, a list (`[]` if cancelled). |
| `save_file(title=None, *, filters=None, default_path=None, force_overwrite=False)` | `os.showSaveDialog` | A path or `None` |
| `select_folder(title=None, *, default_path=None)` | `os.showFolderDialog` | A path or `None` |
| `message_box(title, message, *, buttons="OK", icon="INFO")` | `os.showMessageBox` | `"OK"`, `"CANCEL"`, `"YES"`, `"NO"`, `"ABORT"`, `"RETRY"` or `"IGNORE"` |
| `confirm(title, message, *, icon="QUESTION")` | `os.showMessageBox` (`YES_NO`) | `True` only for Yes |
| `notify_native(title, body, *, icon="INFO")` | `os.showNotification` | `None` |
| `clipboard_text()` | `clipboard.readText` | The text, or `""` if the clipboard holds no text |
| `set_clipboard_text(text)` | `clipboard.writeText` | `None` |
| `open_url(url)` | `os.open` | `None` |

The values each argument accepts:

* `buttons`: `OK`, `OK_CANCEL`, `YES_NO`, `YES_NO_CANCEL`, `RETRY_CANCEL` or
  `ABORT_RETRY_IGNORE`.
* `icon`: `INFO`, `WARNING`, `ERROR` or `QUESTION`.
* `filters`: `[("Name", ["ext", ...]), ...]`, or the native
  `{"name": ..., "extensions": [...]}` form. Each extension is 1 to 32 letters
  or digits (`png`, not `.png` or `*.png`), or `*`. At most 32 filters with 64
  extensions each. Names must be non-empty and printable.
* Text arguments: titles are limited to 1024 characters, messages and bodies to
  64 KiB, clipboard text to 16 MiB. NUL characters are rejected.

Dialog calls wait up to 24 hours for the user. The SDK's 30-second request
timeout does not apply to them.

Other exports from `neutralino.ui`:

* `AppPaths(app_id, *, platform=None, env=None)`, with:
  * `location(kind)`, which returns the path without creating it.
  * `locations()`, which returns all of them.
  * `ensure(kind)`, and the properties `data_dir`, `config_dir`, `cache_dir`,
    `log_dir` and `state_dir`, which create the directory.
* `Settings(path, *, max_bytes=1 MiB)`, with:
  * `get`, `set`, `update`, `delete`, `clear`, `as_dict` and `reload`.
  * The mapping operators `[]`, `in`, `del` and `len`.
  * `subscribe(fn) -> unsubscribe`, which calls `fn(SettingsChange(changed, removed))`.
* `desktop_routes(*helpers) -> list[str]`, the native routes the named helpers
  need. With no arguments it returns the routes of all helpers.
* `DesktopHelpers`, the async helper implementation (`app.desktop`).

## Application id

`app.paths` needs a directory-safe id. Ids may contain ASCII letters, digits,
`_` and `.`. They must start with a letter or digit, be at most 128 characters
long, and contain no `..`, no trailing `.` and no Windows device name (`CON`,
`NUL`, ...). These are the characters the runtime's `applicationId` accepts. The
facade takes the first of these that is set:

1. **`app_id=`.** When the config has no `applicationId`, the facade also
   writes this value into the config, so the runtime's `applicationId` and
   `app.paths` use the same id. If a config sets a different `applicationId`,
   the facade raises `ValidationError`. When `config=` is a file path, the
   facade reads the file at construction.
2. **The config's `applicationId`**, from a mapping or a file.
3. **A slug of `title`.** For example, `"My Tool"` becomes `my_tool`. The
   runtime keeps its own `applicationId`, which the core derives from the
   project path (independent audit A17). Two projects with the same title
   share their directories. Pass `app_id=` to avoid both issues.
4. **No title.** The facade uses the id the core derives from the project
   path, `org.neutralinopython.app.p<hash>`.

## Directories

The directories come from the environment the runtime gets: `env=` if it is
given, otherwise `os.environ`. An isolated environment therefore isolates the
directories too. On POSIX systems, every directory the helpers create, missing
parents included, gets mode `0o700`. Existing directories keep their mode.
Constructing the application creates nothing.

| Kind | Linux / BSD (XDG) | macOS | Windows |
| --- | --- | --- | --- |
| data | `$XDG_DATA_HOME/<id>` (`~/.local/share/<id>`) | `~/Library/Application Support/<id>/data` | `%APPDATA%\<id>\data` |
| config | `$XDG_CONFIG_HOME/<id>` (`~/.config/<id>`) | `~/Library/Application Support/<id>/config` | `%APPDATA%\<id>\config` |
| cache | `$XDG_CACHE_HOME/<id>` (`~/.cache/<id>`) | `~/Library/Caches/<id>` | `%LOCALAPPDATA%\<id>\cache` |
| state | `$XDG_STATE_HOME/<id>` (`~/.local/state/<id>`) | `~/Library/Application Support/<id>/state` | `%LOCALAPPDATA%\<id>\state` |
| log | `<state>/log` | `~/Library/Logs/<id>` | `%LOCALAPPDATA%\<id>\log` |

* **Unset or relative variables.** Relative `XDG_*` values are ignored, as the
  XDG Base Directory specification requires. If `%APPDATA%` or
  `%LOCALAPPDATA%` is unset or relative, the helpers use
  `%USERPROFILE%\AppData\Roaming` or `%USERPROFILE%\AppData\Local`.
* **Tested platforms.** The macOS and Windows layouts are unit-tested by
  simulating the platform and environment. The Windows layout was also run
  natively on Windows 11 (`reports/windows-desktop/desktop_helpers.py`); macOS
  was not.

## Settings

* **Writes.** Every mutation is a single atomic write. The helper writes a
  temporary file (mode `0o600`) in the same directory, flushes and `fsync`s it,
  replaces the old file with `os.replace`, then `fsync`s the directory on
  POSIX. If the write fails, the old file and the in-memory values stay
  unchanged.
* **Values.** Only JSON values are accepted: `None`, `bool`, `int`, finite
  `float`, `str`, and lists, tuples and mappings with string keys. Tuples are
  stored as lists. `NaN`, `Infinity`, non-string keys, bytes, sets and other
  objects raise `ValidationError`. Keys must be non-empty strings of at most
  256 characters.
* **Size.** The serialized file is capped at `max_bytes` (1 MiB by default).
  A write over the cap raises `ValidationError`.
* **Corrupt files.** A file that cannot be read is renamed to
  `settings.json.corrupt-<YYYYmmddTHHMMSS>`, and the settings start empty. That
  covers invalid JSON, non-UTF-8 data, a top level that is not an object,
  `NaN`, and files over the cap. The warning names the file and the reason,
  such as `invalid JSON (Expecting value at line 1 column 5)`, but never the
  file's content.
* **Concurrency.** Settings are thread-safe within one process. Several
  processes writing the same file are not coordinated: the last write wins.
  `reload()` re-reads the file.
* **Subscribers.** Subscribers run synchronously on the thread that made the
  change, after the write. A failing subscriber is logged and does not undo the
  change.

## Window geometry (`remember_geometry=True`)

**What is saved.** The main window's size and position, plus a maximized flag,
are saved to `paths.state_dir / "window-geometry.json"`.

**When it is saved:**

* **Polling.** The window is polled once per second through `window.getSize`,
  `window.getPosition`, `window.isMaximized` and `window.isMinimized`. A new
  geometry is written only after it has been the same for two polls.
* **Orderly stop.** On `shutdown()`, or when `run()` returns after
  `request_stop()`, the geometry is captured and saved once more.
* **User closes the window.** The runtime process exits, so the last poll
  stands. Changes made in the last second or two before closing can be lost.
* **Minimized or maximized.** Minimized windows are not saved. When the window
  is maximized, the flag is saved and the last normal size and position are
  kept.

**Restore.** The saved geometry is restored at startup through the window
config, without moving the window after it appears:

* `width` and `height`, which replace the `width=` and `height=` arguments.
* `x` and `y`, with `center` set to false.
* `maximize`.

In bundle mode these are passed as the runtime's `--window-*` flags. The
runtime's own `useSavedState` is set to false unless you set it, so the two
mechanisms do not conflict.

**Bounds:**

* Sizes are clamped to 160–16384 pixels.
* A saved position with a coordinate beyond ±16384 is dropped.
* The helpers do not check which monitors are connected. A window saved on a
  monitor that has since been disconnected is not moved back on screen.

**Permissions.** The four window routes are added to `native_allow_list`
automatically:

* If you pass a list, they are appended to it.
* If you pass nothing, they become the list, on top of the SDK minimum.
* With `"*"`, nothing is added because everything is allowed.

If your config sets its own `nativeAllowList` or `nativeBlockList`, nothing is
added; allow the routes there yourself. A refused route is logged once and
persistence stops. It never raises. As with every route, the page gets the
same permissions (ADR-006/017).

**Wayland.** GTK cannot read or set a window's global position on Wayland, so
only the size is saved and restored there. The SDK treats the runtime as
running on Wayland when `GDK_BACKEND` starts with `wayland`. If `GDK_BACKEND`
is unset, it treats `WAYLAND_DISPLAY` or `XDG_SESSION_TYPE=wayland` as
Wayland. `GDK_BACKEND=x11` (XWayland) uses X11 and keeps positions.

**Measured.** Verified on X11 under a private Xvfb with no window manager,
across two runs:

* The size and position were restored exactly.
* The final save on shutdown recorded a move made just before.

On a Windows 11 desktop a 700x500 window moved to (210, 160) was saved and
restored exactly at the next start.

Not measured: Wayland compositors, real X11 window managers (which may adjust
positions for decorations), macOS.

## Platform caveats of the native helpers

### Dialogs (open, save, folder, message box)

**Backends.** The stock runtime uses portable-file-dialogs:

* Linux: it starts one of `zenity`, `kdialog`, `qarma` or `matedialog`,
  whichever it finds on `PATH`. A desktop without any of them has no dialogs.
  That case was not measured here.
* macOS: `osascript`.
* Windows: the native Win32/COM dialogs. Measured on Windows 11: message
  boxes return the pressed button (`OK`, `NO`, ...), the open, save and folder
  dialogs return the chosen path or `[]`/`""` when cancelled, and paths use
  forward slashes (`C:/Users/...`).

**Filters.** The runtime turns each extension into `*.<ext>`, so a custom
`"*"` becomes `*.*`. Without `filters`, the runtime uses `All files|*`.
Observed zenity arguments include `--file-filter Images|*.png *.jpg`.

**Message box results.** With zenity, an answer the runtime cannot map is
reported as `OK`. With the test stub, which prints nothing, `message_box(...,
buttons="YES_NO")` returned `"OK"`, so `confirm()` returns `False`.

**Blocking.** Dialogs block until the user answers. Never call them from a
test against a live session. The native tests use recording stubs.

### Notifications

* Linux: portable-file-dialogs ran `zenity --notification --window-icon
  information --text "<title>\n<body>"`. This was observed with the stub.
* macOS: `NSUserNotificationCenter` when the app runs as an app bundle,
  otherwise `osascript`.
* Windows: a toast shown in the notification area; Windows names the sender
  `neutralino-win_x64.exe` (measured on Windows 11).

### Clipboard

**Backend.** The runtime's `clip` library handles the clipboard. On Linux it
uses X11 selections.

**Measured.** Under Xvfb, a text round trip through `set_clipboard_text` and
`clipboard_text` works, from both the async and the blocking facade.

**Lifetime on X11.** The X11 selection is served by the runtime process. After
the process exits, the text stays available only if a clipboard manager copied
it.

On Windows 11, text and HTML round trips, `get_format` and `clear` work.

**Not measured:** Wayland without XWayland, macOS.

### `open_url`

**Accepted URLs.** Only these are opened:

* `http` and `https` URLs with a host and without `user:password@`.
* `mailto:` URLs.

`file:`, `javascript:`, `data:` and custom schemes are refused with
`ValidationError`.

**Shell quoting.** On Linux the runtime runs `xdg-open "<url>"` through
`/bin/sh` (`open "<url>"` on macOS), which follows from upstream
`api/os/os.cpp`. So the URL must consist only of RFC 3986 characters other than
`$`. Percent-encode spaces, quotes, `` ` ``, `\`, `$`, control characters and
non-ASCII text. A stray `%` that is not followed by two hex digits is also
refused.

**Windows.** The runtime uses `ShellExecute`.

**Measured.** In the native tests the `xdg-open` stub received exactly the
accepted URL. Refused URLs never reached the runtime.

### Window icon (`set_icon`)

The app's start icon needs no helper: see
[packaging.md](packaging.md#application-icon). `Window.set_icon(path)` changes
it later; it stages the file in the instance root first. Limits of the pinned
runtime, measured on 6.11.0:

* **Linux, files under 4096 bytes.** The runtime ignores them (it never
  finishes the image loader). `set_icon` pads a small PNG to 4096 bytes with a
  text chunk (the image is unchanged) and refuses a small JPEG, ICO, BMP or GIF
  with a message to use a PNG. The raw core route
  (`app.native.window.set_icon`) has no such fix.
* **Linux X11, 512 pixels or more.** GTK sets no `_NET_WM_ICON`; use at most
  511 pixels (the start icon is scaled to 256).
* **Linux native Wayland.** GTK 3 cannot set a window icon; the desktop shows
  the icon of the menu entry that matches the app id.
* **`--bundle`.** The runtime reads icon paths only inside `resources.neu`, so
  a staged file is not found and `set_icon` does nothing. The raw route takes a
  path inside the bundle.

## Permissions

The UI facade starts from the SDK's minimal native allow list. Each helper
needs its route; `ui.desktop_routes(...)` lists the routes for the helpers you
name. When the allow list refuses a route, the helper raises `NativeError`
(`NE_RT_NATPRME` or `NE_RT_APIPRME`). The message names the route and the
`native_allow_list=` fix. Upstream applies one policy to the page and to
Python, so allowing a helper's route also allows the page to call it.
