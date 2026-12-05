# Platforms and security model

## Platform status (this version)

| Platform | Status |
|---|---|
| Linux x86_64, X11 code path | verified under a private Xvfb only; no real X11 desktop session was available |
| Linux x86_64, KDE Plasma Wayland | smoke-verified once (launch, title, RPC round trip, second window, clean exit); manual GUI checklist not run |
| Linux x86_64, GNOME Wayland | not verified |
| Linux arm64/armhf | not verified |
| Windows 11 / Server 2022 x64 | supported (WebView2 required): unit suite in CI; on a desktop, windows, dialogs, tray, notifications, clipboard, icons, `run.bat` portable builds and the update flow verified. No managed install; `os.setTray` may attach to another Neutralino app's window (upstream) |
| macOS arm64/x64 | not verified |
| Windows arm64 | unsupported (no official runtime binary) |

Linux packages (Debian/Ubuntu): `libwebkit2gtk-4.1-0`, `libgtk-3-0`, `libayatana-appindicator3-1`
(tray), and one of `zenity`/`kdialog`/`qarma`/`matedialog` (dialogs, notifications).
`neutralino doctor` reports what is missing. `window.set_badge` does nothing on Linux.
Never claim a platform as verified from this table's unverified rows.

## Security model

- One trust domain: the runtime, every page it serves and the Python backend. Do not load untrusted
  remote content into a window that has the native API.
- The allow list, block list and `filesystemScopes` apply to the page and to Python alike (ADR-006).
  A profile is a permission list, not a sandbox: Python keeps every privilege of its process.
- The frontend can call only functions you exposed with `@app.expose()`; there is no eval and no
  generic native proxy for pages.
- Upstream limitation (ADR-016): the runtime's local HTTP server does not normalise paths and hands
  the one-time token to the first requester. Any local process that finds the port can read the
  user's files while the app runs. The SDK keeps window mode and `tokenSecurity: "one-time"` but
  cannot fix this without forking the runtime. Do not run on shared multi-user machines with private data.
- `os.exec_command`/`spawn_process` run through `/bin/sh -c`; `commandAllowList` is not a shell
  filter. Never build a command string from untrusted input.
- Credentials (runtime token, connect token) stay in memory: not in argv, environment, logs or `repr`.
- Files created through native APIs are 0600/0700 (runtime umask 077). Use
  `filesystem.set_permissions` when others must read them.
- Runtime archives are checked against SHA-256 values in the shipped lock; upstream publishes no
  signatures, so a hash proves the bytes match the reviewed release, nothing more.

## Performance (one machine, Linux x86_64, measured once)

Python to native call 0.22 ms; page round trip about 44 ms (the runtime lacks `TCP_NODELAY`);
10,000 stream items about 30 s with batched credit. For bulk data send fewer, larger items
(up to 256 KiB). Memory was not measured.
