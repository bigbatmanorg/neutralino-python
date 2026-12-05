# Desktop helpers (`neutralino.ui`)

Validated wrappers over native dialogs, notifications, clipboard and `os.open`, plus per-app
directories and atomic JSON settings. They call the native API (they add argument validation and
clearer permission errors, no new native features). Needed routes: `ui.desktop_routes(*helpers)`.

| Helper | Native route | Result |
|---|---|---|
| `open_file(title=None, *, filters=None, multiple=False, default_path=None)` | `os.showOpenDialog` | path, or `None` if cancelled; `multiple=True`: list |
| `save_file(title=None, *, filters=None, default_path=None, force_overwrite=False)` | `os.showSaveDialog` | path or `None` |
| `select_folder(title=None, *, default_path=None)` | `os.showFolderDialog` | path or `None` |
| `message_box(title, message, *, buttons="OK", icon="INFO")` | `os.showMessageBox` | `"OK"`, `"CANCEL"`, `"YES"`, `"NO"`, `"ABORT"`, `"RETRY"`, `"IGNORE"` |
| `confirm(title, message, *, icon="QUESTION")` | `os.showMessageBox` | `True` only for Yes |
| `notify_native(title, body, *, icon="INFO")` | `os.showNotification` | `None` |
| `clipboard_text()` / `set_clipboard_text(text)` | `clipboard.readText` / `writeText` | text or `""` / `None` |
| `open_url(url)` | `os.open` | `None` |

- `buttons`: `OK`, `OK_CANCEL`, `YES_NO`, `YES_NO_CANCEL`, `RETRY_CANCEL`, `ABORT_RETRY_IGNORE`.
  `icon`: `INFO`, `WARNING`, `ERROR`, `QUESTION`.
- `filters`: `[("Images", ["png", "jpg"])]`; extensions are 1-32 letters or digits (`png`, not `.png`) or
  `*`; at most 32 filters with 64 extensions each.
- Limits: titles 1024 characters, messages and bodies 64 KiB, clipboard text 16 MiB, no NUL.
- Dialog calls wait up to 24 hours; the 30-second request timeout does not apply.
- Blocking facade: helpers block and raise `RuntimeError` on the loop thread; use
  `await app.desktop.<name>(...)` in async callbacks. Before `start()`: `StartupError`.

```python
from neutralino import ui

app = ui.Application(title="Pick", profile="trusted")


def pick() -> None:  # sync callback on a worker thread
    path = app.open_file("Open image", filters=[("Images", ["png", "jpg"])])
    if path is not None:
        app.settings.update(last_file=path)
```

## Directories and settings

`app.paths` (`ui.AppPaths(app_id)`): `data_dir`, `config_dir`, `cache_dir`, `log_dir`, `state_dir`
(created on first use, mode 0700 on POSIX); `location(kind)` returns the path without creating it.
Linux uses XDG (`~/.local/share/<id>`, `~/.config/<id>`, `~/.cache/<id>`, `~/.local/state/<id>`).
Relative `XDG_*` values are ignored. The Windows layout also ran natively on Windows 11; macOS is unit-tested
by simulation only.

`app.settings` is `ui.Settings(config_dir / "settings.json")`: `get`, `set`, `update`, `delete`,
`clear`, `as_dict`, `reload`, mapping operators, `subscribe(fn) -> unsubscribe`. Each write is atomic
(temp file, fsync, `os.replace`); only JSON values, files up to 1 MiB; an unreadable file is renamed
`settings.json.corrupt-<time>` and settings start empty; threads are safe, several processes are not
coordinated (last write wins).

Application id: `app_id=` wins, else the config's `applicationId`, else a slug of `title`
(two projects with the same title share directories: pass `app_id=`).
