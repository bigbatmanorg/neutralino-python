# Storage and settings

## Choose where data lives

| Data | Place |
|---|---|
| Small preferences | `app.settings` (`ui.Settings`, atomic JSON in `app.paths.config_dir`) |
| A value kept in sync with a component | `ui.State(...).persist(app.settings, "key", decode=fn)` |
| Application data (database, documents) | `app.paths.data_dir`, with the standard library (`sqlite3`, `json`) |
| Caches, logs | `app.paths.cache_dir`, `app.paths.log_dir` |
| Runtime key-value storage | native `storage.*` (`examples/native/storage.py`; keys 1-50 chars `A-Za-z0-9_-`) |
| Browser `localStorage` | cache at best; never authoritative |

All per-OS paths come from `ui.AppPaths(app_id)`: pass `app_id=` to `ui.Application` so two apps never share
directories. In a managed install the app's data directory sits beside `versions/` and is never touched by
installs, updates or rollbacks; data migrations must stay compatible with the previous version or back up
their data (nothing rolls data back).

## Settings file behaviour

Every mutation is one atomic write (temp file, fsync, `os.replace`); a failed write leaves file and memory
unchanged. JSON values only (finite numbers, string keys); keys are non-empty strings up to 256 characters;
the file is capped at 1 MiB (`ValidationError` beyond). A file that cannot be read is renamed
`settings.json.corrupt-<time>` and settings start empty. `settings.subscribe(fn)` calls
`fn(SettingsChange(changed, removed))` on the writing thread after the write.

```python
from neutralino import ui

prefs: ui.State[dict] = ui.State({"theme": "light", "volume": 5})


def decode(raw: object) -> dict:
    if not isinstance(raw, dict) or raw.get("theme") not in ("light", "dark"):
        raise ValueError("invalid prefs")  # a raising decode ignores the stored value
    return {"theme": raw["theme"], "volume": max(0, min(10, int(raw.get("volume", 5))))}


# after creating the application:  prefs.persist(app.settings, "prefs", decode=decode)
```

Source: `examples/patterns/persistence.py` (also mirrors the value to native storage and restores from it when
the file is missing, which needs `storage.setData` and `storage.getData` allowed).

## SQLite

Keep one connection behind a lock (or one per thread), create the schema on start, use parameters for
values and whitelists for identifiers (`examples/patterns/sqlite.py`). Store the file under
`app.paths.data_dir`. Close the connection when the app stops. Do not store secrets in settings; they are
plain JSON (0600 on POSIX).

## Settings pages

Generate a page from a schema and validate in Python (`examples/patterns/settings_page.py`), or use
`ui.blocks.SettingsPanel([ui.blocks.SettingSpec(key, label)], value=...)` with `on_change`; the
the packaged `settings` example example validates every field, shows errors on the right field and
saves atomically.
