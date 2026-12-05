# Spec 24 M0: window icon and app identity probes

Date 2026-12-05. Runtime: the pinned Neutralinojs 6.11.0 binaries, run directly
without the SDK (Linux binary SHA-256 `b6ac7dec87281003…`, equal to
`_data/upstream-lock.json`). Lab machines are named generically; their addresses
stay out of the repository.

## Probes (`probes/`)

| Script | What it does |
| --- | --- |
| `icon_probe.py` | Builds a throwaway app (flat PNG icon of a chosen byte size, optional tEXt padding, directory or `resources.neu` bundle, icon from config or `--window-icon`, optional per-app symlink as `argv[0]`, optional page that calls `Neutralino.window.create`), starts the runtime on an X display and reads `_NET_WM_ICON` and `WM_CLASS` with `xprop` |
| `on_xvfb.sh` | Runs a command on a private Xvfb with `WAYLAND_DISPLAY` removed and `GDK_BACKEND=x11` (without this, GTK opens on the user's live Wayland session) |
| `wl_probe.py`, `wl_run.sh` | Starts the runtime as a native Wayland client inside a private `kwin_wayland --virtual` session and reads each window's `resourceClass` and `desktopFileName` (the xdg_toplevel app id) through a KWin script |
| `win_probe.py` | Windows: same apps, reads the window's icon handles with `WM_GETICON` (`ICON_BIG`, `ICON_SMALL`) |

## Results (`logs/`)

| Question | Linux X11, local (Debian 13) | Linux X11, lab (Debian 13, GTK 3.24.49, gdk-pixbuf 2.42.12, WebKitGTK 2.54.3) | Linux Wayland, lab (KWin 6.3.6 `--virtual`) | Windows Server 2022 lab |
| --- | --- | --- | --- | --- |
| (a) Icon of 158 / 4090 bytes, from config or flag | not set | not set | not probed (see below) | set |
| (a) Icon of 4096 bytes (padded with tEXt), config or flag | set | set | not probed | set |
| (b) App identity, `argv[0]` = runtime binary | `WM_CLASS` `neutralino-linux_x64` | same | app id `neutralino-linux_x64` | not applicable |
| (b) App identity, `argv[0]` = symlink `bin/org.example.probe` | `WM_CLASS` `org.example.probe` | same | app id (`desktopFileName`) and `resourceClass` `org.example.probe` | not applicable |
| (c) Symlinked `argv[0]`: runtime starts, `--path` honoured (app loads, icon read from the app path) | yes | yes | yes | not applicable |
| (c) Page calls `Neutralino.window.create` (re-runs `NL_ARGS[0]`) under the symlink | child window opens, `WM_CLASS` `org.example.probe`, icon set | not run | not run | not applicable |
| (d) Bundle mode, icon inside `resources.neu` (config) | set | set | not probed | set |
| (d) Bundle mode, `--window-icon` to a file staged outside the bundle (what `stage_icon` + `set_icon` do) | **not set** | **not set** | not probed | **not set** |

Files: `linux-x11-local.jsonl`, `linux-x11-lab.jsonl`, `linux-wayland-lab.jsonl`,
`windows-ssh-session.jsonl`.

## Conclusions for spec 24

1. **I4 confirmed, Linux only.** On Linux the runtime ignores icon files under
   4096 bytes (local and lab, config and flag alike). Padding a small PNG with one
   tEXt chunk to 4096 bytes makes it load. Windows has no threshold (GDI+ reads
   the stream), and the padded file works there too. D2 stays as written.
2. **D4 confirmed.** A per-app symlink as `argv[0]` sets `WM_CLASS` on X11 and the
   Wayland app id on KWin to the app id. The runtime still starts with `--path`,
   and the page's own `window.create` works and inherits the identity.
3. **I7 confirmed on Linux and Windows.** In bundle mode the runtime reads icons
   only from `resources.neu`, so the current `set_icon` (which stages a file next
   to the bundle) silently does nothing there. D2 changes: the startup icon is
   packed into the bundle by `neutralino build --bundle`. `set_icon` in bundle mode
   refuses files outside the bundle with a clear message.

## How each ran, and limits

- Linux X11: private Xvfb (`on_xvfb.sh`), both machines. Xvfb has no window
  manager, so `_NET_WM_ICON` proves the property was set, not that a panel shows it.
- Wayland: KWin `--virtual` reports the app id only. GTK 3 has no Wayland protocol
  for a window icon, so on Wayland the dock icon has to come from the `.desktop`
  entry whose file id matches the app id (D5). The KWin probe does not read icon
  pixels, so this point is **Not verified**.
- Windows: run from the SSH service session because nobody was logged on, so no
  interactive-session task could run. The Win32 window and its icon handles exist
  there, but WebView2 content does not render, and the taskbar was not seen.
  `WM_GETICON` returning a handle proves the icon was set on the window, not how
  the taskbar shows it.
- Not run: the `window.create` child case on the lab (it needs the client library
  from a checkout); Wayland icon display in a real Plasma or GNOME session; macOS.
