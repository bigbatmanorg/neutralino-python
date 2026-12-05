# Themes, blocks, profiles, local assets and desktop helpers

## Themes

```python
from neutralino import ui

brand = ui.theme(color_scheme="dark", primary_color="teal", radius="md")
app = ui.Application(title="Themed", theme=brand, profile="restricted")
app.set_theme(ui.theme(color_scheme="light"))  # every window, at run time
# inside a handler: ui.current_window().set_theme(**ui.theme(color_scheme="dark")) for one window
```

- `theme="system"` (default), `"light"`, `"dark"` or a mapping from `ui.theme(...)`, which validates
  tokens: `color_scheme`, `primary_color`, `radius`, `font_family`, `font_family_monospace`,
  `colors` (name -> ten shades), `spacing`, `font_sizes`, `reduced_motion`.
- A custom palette: `ui.theme(primary_color="brand", colors={"brand": [ten hex shades, lightest first]})`
  (`examples/patterns/theme_from_backend.py` generates the shades from one colour).
- `classes=` and `styles=` on any component; stylesheets only from your own local files
  (`app.add_css_file`). The system colour-scheme listener is disposed with the window.

## `ui.blocks`

Typed compositions of components that own their children and expose typed props and events:
`StatsGrid`/`StatItem`, `SettingsPanel`/`SettingSpec`, `Sidebar`/`NavItem`, `UsersTable`,
`UploadPanel`, `EmptyState`, `InfoCard`, `DashboardGrid`, `Header`, `Footer`, `FilterPanel`,
`SortableList`, `LanguagePicker`, `UserMenu`, and more (`dir(ui.blocks)`).

```python
from neutralino import ui

grid = ui.blocks.StatsGrid([ui.blocks.StatItem("orders", "Orders", 42)], cols=3)
```

Real use: the packaged `dashboard` example (`StatsGrid`), `workspace/settings/app.py`
(`SettingsPanel`), `workspace/tasks/app.py`. Inspect a block's signature with
`python -c "import inspect; from neutralino import ui; print(inspect.signature(ui.blocks.SettingsPanel))"`.

## Native permission profiles

`ui.Application(profile=...)` picks the runtime's `nativeAllowList`. It applies to the page and to
Python's own native calls alike (ADR-006) and is not a sandbox for Python.

| Profile | List |
|---|---|
| `"restricted"` | `app.broadcast`, `app.exit`, `extensions.dispatch`, `extensions.getStats`, `window.setTitle` (template default) |
| `"trusted"` | restricted plus the typed desktop helpers: dialogs, message box, notifications, clipboard text, `os.open`, window geometry/full screen/icon. No `os.execCommand`, `spawnProcess`, `filesystem.*`, `storage.*`, `computer.*` |
| `"custom"` | exactly `native_allow_list=` plus the SDK minimum, or `"*"` |

```python
from neutralino import ui

app = ui.Application(
    profile="custom",
    native_allow_list=[*ui.profile_routes("restricted"), "storage.setData", "storage.getData"],
)
```

`profile_routes("restricted" | "trusted")` returns the list. A fixed profile with `native_allow_list=`
or with a config that sets its own lists raises `ValidationError`. `remember_geometry=True` adds its
four window routes to any profile. Without a profile the core rules apply.
Refused route: the call raises with code `NE_RT_NATPRME`.

## Local assets and custom code

```python
from neutralino import ui

app = ui.Application(
    title="Assets", asset_roots=["../shared"]
)  # extra roots, resolved from this file
app.add_css_file("web/app.css")  # loaded in every window
app.add_js_module("web/parts.mjs")  # ES module for custom components
logo = app.add_asset("web/logo.png")  # -> "custom/files/logo.png" for an image src
app.add_asset_dir("web/img", prefix="img")
```

Rules (violations raise `ValidationError`): paths are relative to the file that created the
application, never the working directory; no `..`; the real path (symlinks followed) lies in the
application directory or an `asset_roots` entry; files inside the installed `neutralino` package are
refused; `.css`, `.js`/`.mjs` by kind; regular files up to 64 MiB; `add_asset_dir` skips hidden files
and symlinks. Everything is served locally from a per-user staging directory; nothing comes from a CDN.

## Desktop helpers (profile `trusted` or `ui.desktop_routes(...)`)

On both application classes: `open_file`, `save_file`, `select_folder`, `message_box`, `confirm`,
`notify_native`, `clipboard_text`, `set_clipboard_text`, `open_url`, plus `app.paths` (`AppPaths`),
`app.settings` (atomic JSON `ui.Settings`), `app.app_id`. On the blocking `ui.Application` they block
and raise `RuntimeError` on the loop thread (use `await app.desktop.<name>(...)` in async callbacks);
before `start()` they raise `StartupError`. Dialogs wait up to 24 hours. Filters are
`[("Images", ["png", "jpg"])]` with bare extensions. `app_id` allows ASCII letters, digits, `_`, `.`,
at most 128 characters, no `..`. Directories per OS: XDG on Linux; Windows (`%APPDATA%`,
`%LOCALAPPDATA%`) also verified natively; macOS unit-tested by simulation only. A settings file that cannot be read is renamed `*.corrupt-<time>`.

```python
from neutralino import ui

app = ui.Application(
    title="Inventory",
    app_id="org.example.inventory",
    remember_geometry=True,
    native_allow_list=ui.desktop_routes("open_file", "clipboard_text", "open_url"),
)
app.settings.set("theme", "dark")
```
