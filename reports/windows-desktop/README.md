# Windows desktop checks (0.3.0)

Run 2026-12-05 on Windows 11 Pro x64 (build 26300), CPython 3.13.18 (3.11.18 for
`run.bat`), WebView2, the pinned `neutralino-win_x64.exe` 6.11.0, from the
working tree of the 0.3.0 changes. These checks drive the real runtime on a real
desktop session: they open windows, dialogs, a tray icon and a notification, so
run them on a machine you are not using. Each takes its paths as arguments; set
`NEUTRALINO_PYTHON_CACHE`, `APPDATA` and `LOCALAPPDATA` to a scratch folder so
nothing touches your own profile. The automated test suite cannot cover these
because its native harness is Linux/Xvfb only (`tests/conftest.py`).

| Script | What it checks | Result |
|---|---|---|
| `hidden_stop.py` | stop of a hidden and a visible window | hidden: 0.34 s, exit 0 (was 10.02 s, exit 1 before the fix); visible: 0.09 s, exit 0 (final code, e0f6f3a) |
| `native_features.py OUT` | clipboard text and HTML round trip, `get_format`, `clear`; window icon (`WM_GETICON`); `os.set_tray`; `os.show_notification`; message box OK and YES_NO; open dialog (pick a file, cancel); save dialog (type a name); folder dialog (cancel). Dialogs are found by title through Win32 and answered by clicking their buttons | all pass: `OK`, `NO`, `[".../pick-me.txt"]`, `[]`, `".../saved.txt"`, `""`; big and small icon set; notification shown (screenshot) |
| `tray_menu.py DIR` | which window owns the tray icon; the shell's click on it opens the menu; a menu choice arrives as `trayMenuItemClicked` | pass with no other Neutralino window open: `{'id': 'b', 'text': 'Item B', ...}`. With another Neutralino app's window in front, the icon went to that window (upstream limit, `WIN-TRAY-001`) |
| `update_flow.py REPO WORK RUNTIME` | the flow of `tests/e2e/test_updates_e2e.py`: install 1.0.0 (the release's own launcher `--install`), stage 1.1.0, trial and confirm, stage a broken 1.2.0, trial exits 3, rollback to 1.1.0 and quarantine | 11 of 11 checks pass |
| `portable_run_bat.py RUN_BAT SHOT PYDIR` | `neutralino init --template python-ui` + `neutralino build`, then `run.bat` with no `py` launcher and only `python` on PATH; close the window | the page renders with the generated icon in the title bar and taskbar; `run.bat` exits 0 |
| `terminal_check.py WORK PYDIR` (F02A, Windows Server 2022, WebView2 158) | `neutralino init` + `runtime install` + `build --abi-payload pywinpty==3.1.2 --abi-tag cp313-win_amd64`; the folder copied and started by `run.bat` with a CPython 3.13 that has no pywinpty; `ui.Terminal` with cmd.exe on ConPTY: typing (SendInput), Ctrl+C to a Python program, window resize, close | 11/11 twice (`reports/final-cycle/F02A/evidence/windows/terminal-gui/`) |
| `streaming_check.py WORK` (F02C, Windows Server 2022, WebView2 158) | `ui.StreamingMarkdown` fed by the streaming chat pattern's `SSEClient` (POST, local fake OpenAI-compatible endpoint), `ui.StreamingText` with 2000 multi-byte lines, `fail()`, `ui.LogViewer` with 20,000 records and `max_records=5000`; close | 6/6; text equal to the source, 5000 kept / 15000 dropped, exit 0; the screenshot shows the final Markdown (table, code, link, script filtered), the followed text, the error line and the dropped count (`reports/final-cycle/F02C/evidence/windows/streaming-gui/`) |
| `desktop_helpers.py` | `app.paths` on Windows, `app.settings`, `desktop.clipboard_text`, `remember_geometry` across two runs | paths follow `%APPDATA%`/`%LOCALAPPDATA%`; settings and a 700x500 window at (210, 160) restored exactly |

Defects found and fixed with tests: the hidden-window stop
(`tests/unit/test_windows_stop.py`) and `run.bat` requiring the `py` launcher
(`tests/unit/test_run_bat_windows.py`). Not checked here: managed install
(`neutralino build --mode managed` and the generated installer are Linux only),
Windows on ARM (no runtime binary), multiple monitors, high-contrast themes.
