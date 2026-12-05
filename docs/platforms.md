# Platforms

| Platform | Status | Notes |
|---|---|---|
| Linux x86_64, X11 code path | verified under a private Xvfb only | the full test suite runs on a private Xvfb display (`GDK_BACKEND=x11`); a real X11 desktop session was not available |
| Linux x86_64, KDE Plasma Wayland | smoke-verified | `tests/e2e/test_wayland_smoke.py` (launch, title, RPC round trip, second window, clean exit) passed under KDE's `kwin_wayland --virtual` on Debian 13 (WebKitGTK 2.54.3), and earlier once on a live KDE session (`reports/test-results/wayland-smoke.json`). The manual GUI checklist has not been run |
| Linux x86_64, GNOME Wayland | not verified | never run |
| Linux arm64 / armhf | not verified | official binaries exist; CI workflow provided |
| Windows Server 2022 and Windows 11 x64 | unit- and smoke-verified | the test suite passes there (tests that need the Linux/Xvfb harness or POSIX behaviour are skipped with a reason; tests that create symlinks need Developer Mode or an administrator account); a real window on the stock runtime and WebView2 ran page-to-Python RPC, two windows and a clean exit; Python UI examples and a portable `neutralino build` render. Windows 11 Pro (0.2.1): the wheel installs in a fresh Python 3.11 venv, `runtime install` verifies the pinned binary, `doctor --smoke` passes. A runtime started with a hidden window ignores the graceful stop (`app.exit`) and is ended after the shutdown grace (about 10 s); a visible window closes at once. Not verified: `run.bat` (needs the `py` launcher), tray, dialogs, notifications, clipboard, the native UI suite. Managed install and update apply are Linux-only. WebView2 required |
| macOS arm64 / x64 | not verified | official binaries exist |
| Windows arm64 | unsupported | no official runtime binary |

Linux runtime packages (Debian/Ubuntu names): `libwebkit2gtk-4.1-0`, `libgtk-3-0`, `libayatana-appindicator3-1` (tray), and one of `zenity`/`kdialog`/`qarma`/`matedialog` (file and message dialogs and notifications: upstream runs these helpers through portable-file-dialogs; libnotify is not used). `neutralino doctor` reports what is missing. `window.set_main_menu` adds a GTK menu bar above the webview; `window.set_badge` is accepted but does nothing on Linux/FreeBSD. Exact commands for the unverified platforms are in `reports/platform-matrix.json`.

Python: 3.11 is the minimum (unit and protocol suites pass on 3.11.18); the locked 3.13 runs the full gate. On Windows the `tzdata` package (a dependency there) supplies the time zones for `ui.DateTimePicker`. Evidence for this table: `maintenance/compatibility.json` and `reports/consolidation/p09/platforms/`.
