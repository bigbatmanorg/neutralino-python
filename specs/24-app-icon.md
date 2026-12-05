# 24 — Application icon by default (proposal)

**Status:** Approved 2026-12-05 by the owner ("Approve, start M0"), with D3a = yes
(apps that declare nothing get the generated icon). Part of the packaging sweep
with spec 23 (order in section 8). M0 done 2026-12-05 (`reports/sweep/m0/icon.md`);
M1–M5 done 2026-12-05 (evidence in the milestone table; M4 on Linux only).

## 1. The workflow we want

```sh
neutralino init my-app --template python-ui    # writes icon.png: a generated, app-specific icon
neutralino run                                 # window, taskbar and dock show that icon
# replace icon.png with your own square PNG -> the same places show yours
neutralino build --mode managed && dist/my-app/install.sh
                                               # the menu entry and dock show it too
```

An app that declares nothing still gets a neat app-specific icon, never the
generic system one. No extra configuration, no new dependency, no native
permission.

## 2. What happens today (0.1.0, read from the code and probed 2026-12-05)

| # | Problem | Evidence |
| --- | --- | --- |
| I1 | No way to declare an app icon | `app.toml` `[app]` keys are `id`, `name`, `version`, `entry` (`_scaffold._APP_KEYS`); no `icon=` on `ui.Application` or `neutralino.Application` |
| I2 | No icon in any template, none shipped in the package | `templates/*` have no icon file; `modes.window.icon` is never set |
| I3 | The only route is `app.window.set_icon()` after start | needs `ui.desktop_routes("set_icon")` in the allow list, so the `restricted` profile of the templates cannot use it; the window starts without an icon either way |
| I4 | **The pinned runtime ignores icon files under 4096 bytes on Linux** | probe on Xvfb/X11, runtime 6.11.0, Debian 13: PNGs (16 to 256 px) of 125, 158, 666, 1108 and 4090 bytes -> no `_NET_WM_ICON`; 4096, 4097, 4110, 16516 and 225148 bytes -> set at once. Cause in `api/window/window.cpp` `setIcon`: `gdk_pixbuf_loader_write` without `gdk_pixbuf_loader_close`; gdk-pixbuf keeps the first 4096 bytes to sniff the format. The SDK's `set_icon` passes files through unchanged, so a small valid PNG silently does nothing |
| I5 | Every app has the same WM_CLASS, so docks group all apps together and cannot match a menu entry | probe: `WM_CLASS = "neutralino-linux_x64"`. GLib takes the program name from `argv[0]`: the same binary started with `argv[0]=org.example.probe` reports `WM_CLASS = "org.example.probe", "Org.example.probe"`. The supervisor trampoline runs `os.execv(path, [path, ...])` |
| I6 | The managed install's menu entry has no icon | `_managed.write_desktop` writes no `Icon=` and no `StartupWMClass=` |
| I8 | **GTK on X11 sets no window icon of 512 × 512 pixels or more** (found in M2) | probe on Xvfb, runtime 6.11.0, startup icon from the config: 128, 256, 300 to 511 px set `_NET_WM_ICON`; 512 px (flat 4096-byte file and the generated 6,433-byte icon) leave it unset, also with `Xvfb -maxbigreqsize 64`. The property would hold 4 × (512² + 2) bytes, just over 1 MiB. Note for probes: xprop prints an empty value for large icons in its default format and reads only 250,000 bytes; read it with `-len 16777216 -f _NET_WM_ICON 32c` |
| I7 | Bundle mode (`--bundle`) cannot read a staged icon, so `set_icon` silently does nothing there | `resources::getFile` reads from `resources.neu` in bundle mode, not from the instance root where `stage_icon` writes. M0 confirmed on Linux and Windows: icon inside the bundle set, `--window-icon` to a staged file outside it not set |

M0 (`reports/sweep/m0/icon.md`) also showed: I4 is Linux-only (Windows sets icons of
any size, and the padded file works there too). I5 also applies to the Wayland app
id on KWin. D4 works as designed on X11 and KWin Wayland.

Upstream facts (pinned source `v6.11.0`): the startup icon comes from
`modes.window.icon` / `--window-icon`, read through `resources::getFile` (path
relative to the app path in directory mode). Linux: one `GdkPixbuf`
(`gtk_window_set_icon`). Windows: one GDI+ `HICON` sent as both `ICON_SMALL` and
`ICON_BIG`. macOS: `NSApplication.setApplicationIconImage` (the dock icon).

## 3. Scope

In: declaring an icon in `app.toml` and in code; a generated default; the window
icon at start for the main and SDK-managed windows on every platform the runtime
supports; the Linux WM_CLASS / app id; `Icon=` and `StartupWMClass=` in the managed
install; templates; the I4 workaround in `set_icon` too.

Out (backlog, only if asked for): the Windows `.exe` resource icon (the runtime is
the stock binary; editing it breaks its recorded SHA-256); Windows/macOS
installers, shortcuts and `.ico`/`.icns` files (managed installs are Linux only,
spec 18); tray icons; per-window different icons at start (`set_icon` still does
that); resizing user icons into several sizes; refreshing the menu icon on an
automatic update (see D6).

## 4. Design

### D1. Declaring the icon

- `app.toml`: optional `[app].icon = "icon.png"`, a path relative to `app.toml`.
- Code: `ui.Application(..., icon=...)` and `neutralino.Application(..., icon=...)`.
  `icon` is a path (relative paths resolve like `set_icon` paths: from the app
  directory), `None` (default: use `[app].icon` of an `app.toml` next to the entry
  script, else the generated default of D3), or `False` (no icon: today's
  behaviour).
- A `modes.window.icon` that the user's own `neutralino.config.json` sets wins.
  As built (M4): the SDK reads that file from the project (the config's folder,
  then the resources folder) and stages it like any other icon, because the SDK
  serves the resources under `/app/` and the runtime cannot open the config's
  path itself.
- Accepted file: PNG only, square, 256 to 1024 px, at most 4 MiB, checked from the
  signature and `IHDR` without decoding. The error names the file, the found
  size or type, and the requirement. (`set_icon` keeps its wider format list.)
- The window gets the icon at most 256 px wide (I8). A larger declared icon is
  decoded and scaled down once by a stdlib PNG decoder (every colour type and bit
  depth, not interlaced) with area averaging, and the result is kept in the icon
  cache under a hash of the file (0.4 s for a 512 px, 1.5 s for a noisy 1024 px
  file on the development machine, in a worker thread). Menu entries and
  packaged copies keep the declared file at full size.

### D2. Applying it at start (no native permission needed)

The SDK stages the icon into the instance root as `icons/app.png` and sets
`modes.window.icon = "/icons/app.png"` in the instance config it writes there
(as built, M2: the same effect as `--window-icon`, without a command-line
argument), for the main window and for every `app.windows.create` window. It's
startup configuration, not a native call, so it works with every profile,
including `restricted`.

I4 workaround, used by staging for both the startup icon and `set_icon`: a PNG
under 4096 bytes is staged with one ancillary `tEXt` chunk added before `IDAT`, so
the file reaches 4096 bytes. The image is unchanged (the 4096-byte padded probe
file loaded). `set_icon` with a JPEG/ICO/BMP/GIF under 4096 bytes is refused
with a message that says why and suggests a PNG. That is a change in behaviour
from "silently nothing", recorded as a fix.

Bundle mode: `neutralino build --bundle` packs the icon into `resources.neu` as
`/app-icon.png` and sets `modes.window.icon` in the packed config; the
SDK stages nothing. (As built: UI apps never run in bundle mode, because
`ui.Application` composes its own resources, so the staging `set_icon` of the UI
layer cannot meet a bundle. The core `window.set_icon` is the raw route and takes
a runtime path, which in bundle mode is a path inside `resources.neu`; the I7
limit is documented in `docs/desktop-helpers.md`.)

### D3. The generated default icon

A small stdlib-only generator (`zlib`, `struct`, `hashlib`) in the package:

- RGBA PNG, 512 × 512 for files (`init`, packaging), 256 × 256 for the window
  (I8): a rounded square (corner radius 22 %, 6 % margin) filled with
  a vertical two-stop gradient; the hue comes from SHA-256 of the app id,
  picked from a fixed list of 12 hues that pass contrast against white text.
- A white monogram: the first letter or digit of the app name (A–Z, 0–9, accents
  folded; anything else gets a generic window glyph). Glyphs are stroked paths
  from a built-in table, drawn with analytic anti-aliasing (coverage per pixel), with no font
  files.
- Deterministic: same app id and name, same bytes. A generator version is
  embedded so a later design change is visible.
- Used at two points: `neutralino init` writes it as `icon.png` and sets
  `[app].icon` (the user can see it and replace it); at run time, when nothing is
  declared (D1 `None` without `[app].icon`), it's generated into the user cache
  (`<cache>/neutralino-python/icons/<key>.png`, atomic write) and reused.
- Budget: generation at most 300 ms on the Linux lab machine (measured in M1); the
  cached path costs one file read.

**Owner decision D3a** (recommended: yes): existing apps that declare nothing
get the generated icon automatically. The alternative is to generate only in `init`,
which leaves existing apps unchanged but means "default" only for new projects.

### D4. One app identity on Linux (WM_CLASS / Wayland app id)

The runtime is started with `argv[0]` set to a per-app symlink
`<instance root>/bin/<app-id>` → the verified runtime binary. GLib then uses the app
id as program name: `WM_CLASS` on X11, and (to verify in M0) the `xdg_toplevel`
app id on Wayland. `argv[0]` stays a real executable path, so the client's
`window.create`, which re-runs `NL_ARGS[0]` (ADR-008), keeps working. The
app path does not change, because the SDK always passes `--path`
(`settings.cpp` uses `argv[0]` only when `--path` is missing). Without an
`app_id`, `argv[0]` is left as today. Windows and macOS: no change.

### D5. Desktop integration of the managed install (Linux)

`neutralino build --mode managed` puts the icon at the package's top level as
`icon.png` (the declared file at full size, else the generated 512 px default) and
names it in `manifest.json` (`app.icon`). `install.py` checks it before
installing anything and copies it to `<data>/<app-id>/menu-icon.png` (atomic;
as built, M3: a name of its own in `MANAGED_NAMES`, so it can't collide with an
app's own `icon.png` data file), and the `.desktop` entry gets
`Icon=<that absolute path>` and `StartupWMClass=<app-id>`. The file id is already `<app-id>.desktop`, which is
what Wayland compositors match against the app id of D4. The uninstaller
removes the icon with the entry (same ownership marker rules). An absolute path
avoids the icon theme's fixed size folders, so no resizing is needed.

### D6. Updates

An automatic update (the launcher switches `current.json`) does not touch
`<data>/<app-id>/menu-icon.png`, and the menu keeps the old icon until the next
`install.sh`. The window icon always comes from the running version, so it
updates. A changed menu icon after an update is backlog.

### D7. Templates

`python-ui`, `hybrid`, `react`: `init` writes `icon.png` (D3) and
`[app].icon = "icon.png"`. Legacy `default` (raw config): `init` writes
`frontend/icon.png` and `modes.window.icon = "/frontend/icon.png"`, the stock
Neutralino way. `init --uv` (spec 23) puts `icon.png` next to `app.toml`. `doctor`
reports the effective icon (declared, generated or none) and its problems
(missing, wrong size, not square).

## 5. Compatibility

- `icon=False` gives exactly the 0.1.0 behaviour. With D3a the default changes
  from no icon to the generated icon; nothing else visible changes.
- `app.toml` without `icon` stays valid. A user config that sets
  `modes.window.icon` is not overridden.
- `set_icon` keeps its signature; small non-PNG files are now refused instead of
  ignored (D2).
- Changing `argv[0]` (D4) changes `NL_ARGS[0]` seen by pages from the runtime path to
  the symlink path. Both are executables that start the same runtime.

## 6. Milestones

| M | Work | Done when |
| --- | --- | --- |
| M0 | Phase Zero probes, scripted and kept as tests or fixtures: (a) the 4096-byte threshold on the Debian 13 lab (X11 and `kwin_wayland --virtual`) and the Windows lab; (b) Wayland app id equals `argv[0]` basename; (c) symlinked `argv[0]` starts, `--path` honoured, `window.create` from the page works; (d) `set_icon` and `--window-icon` in bundle mode | **Done 2026-12-05.** D4 confirmed (X11, KWin Wayland); I7 confirmed (Linux, Windows); threshold Linux-only; D3a = yes. Windows ran from the SSH session (no one logged on), so the taskbar was not seen. The `window.create` child was run locally only |
| M1 | Icon checks and staging with padding (D1 file rules, D2 workaround), `set_icon` fix test-first, generator (D3) with golden-hash tests | A 158-byte PNG via `set_icon` sets `_NET_WM_ICON` on Xvfb (failing test first); generator deterministic; timing measured; issue register entry for I4 |
| M2 | `icon=` on both Application classes, `[app].icon`, startup flag for main and managed windows, runtime fallback with cache, `argv[0]` symlink (D4) | Real-runtime tests on a private display: `_NET_WM_ICON` present and `WM_CLASS` = app id for main and secondary windows, for declared, generated and `icon=False`; `restricted` profile works. **Done 2026-12-05** (`tests/ui/test_app_icon_native.py`, `tests/unit/test_app_icon_identity.py`); I8 found and handled by the 256 px window icon |
| M3 | Builds and managed install (D2 bundle, D5) | Portable, `--bundle` and managed builds show the icon; installed `.desktop` has `Icon=` and `StartupWMClass=`, file exists, uninstall removes it; refusal paths tested. **Done 2026-12-05**: `--bundle` window icon read on Xvfb from a real offline `neu` build (`tests/integration/test_tooling_native.py`); managed install, `--no-desktop`, reinstall, uninstall, generated default and refused icon in `tests/unit/test_build_packaging.py`. Portable builds ship `app.toml` and the declared file in `app/` and resolve them at start like a source checkout (the template screenshots of M4 cover a built app) |
| M4 | Templates and doctor (D7) | Fresh `init` of every template shows its icon in a screenshot read on X11 and Wayland (lab), Windows window/taskbar on the lab; doctor output tested **Done 2026-12-05 for Linux X11**: `tests/ui/test_template_icon_native.py` (python-ui from source and from the portable build, the original scaffold through `modes.window.icon`; the window's centre pixel is the project's own file; mutations of the expected colour and of the config line fail it); `tests/unit/test_cli_templates.py`, `tests/unit/test_cli.py` (doctor). Lab (Debian 13): all five templates started under kwin_x11 + plasmashell with WM_CLASS = app id, doctor reported both icon kinds. Owner check on the KDE Plasma desktop: the python-ui demo shows the icon with `GDK_BACKEND=x11` (XWayland) and none as a native Wayland client from source (expected: GTK 3 has no Wayland window-icon protocol; the dock reads the `.desktop` entry, which only the managed install writes, D5). Windows window/taskbar: not run (owner chose one local demo instead) |
| M5 | Docs and skills | `docs/packaging.md`, `docs/desktop-helpers.md`, `docs/cli.md`, the packaging skill and `docs/manual-checklist.md` MC-ICON updated; generated `_data` copies pass `--check` **Done 2026-12-05** (generators' `--check` in the release gate) |

## 7. Not verified yet

After M0: the Wayland dock icon in a real Plasma or GNOME session (KWin
`--virtual` reported the app id only), the Windows taskbar in an interactive
session, macOS (dock icon). What GNOME Shell and KDE Plasma show in the dock for an
`Icon=` absolute path is checked on the lab in M4, not assumed.

## 8. Packaging sweep with spec 23

Both specs change `_scaffold.py` (`app.toml` keys), the templates, `_managed.py`
and the packaging docs, so they go as one sweep with one docs pass and one
release:

1. Spec 23 M0 and spec 24 M0: probes only, independent; owner decisions 23-D2,
   23-D4 and 24-D3a together.
2. Spec 24 M1–M3: icon runtime and builds (does not depend on uv).
3. Spec 23 M1–M4: uv layout, metadata, lock, updates.
4. Spec 24 M4: templates, including the `--uv` layout from step 3.
5. Spec 23 M5 + spec 24 M5: one docs and skills pass; then one release `0.2.0`
   (version and release need the owner's approval).
