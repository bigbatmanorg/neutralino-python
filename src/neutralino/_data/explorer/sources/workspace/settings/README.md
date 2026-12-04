# Settings app: validated profile, password, notifications, theme and raw config, persisted to a JSON file

A `neutralino.ui` app in one `ui.Tabs` layout. Python validates every value and shows the
message on the field it refused; saved values go to a JSON file with an atomic replace (a
corrupt or invalid file is ignored on load). Profile (name, e-mail, live initials avatar),
Security (strength meter scored by Python while you type; only a salted PBKDF2 hash of the
demo password `Demo#2026` is kept, in memory), Notifications (`ui.blocks.SettingsPanel`),
Appearance (colour scheme, theme colour, accent colour), Advanced (the raw configuration in
a `JsonInput`, validated key by key; the data paths; "Reset data" after a confirmation).
Pure Python, no Node.js.

## Run

```sh
neutralino runtime install        # once: the pinned Neutralino runtime
python app.py settings.json       # settings persist in settings.json between runs
python app.py                     # or: a fresh temporary settings file
```

## Build

```sh
neutralino build                  # portable app in dist/<folder name>/, start it with run.sh
```

## Expected output

A window titled `Settings` with the tabs `Profile`, `Security`, `Notifications`,
`Appearance` and `Advanced`. The Profile tab shows the name and e-mail from the settings
file (default `Alex Morgan`, avatar `AM`) and `Save profile`. An empty name or an invalid
e-mail is refused under the field (`Enter a valid e-mail address`); a valid save writes
`settings.json`, and the next start shows the saved values.

## Test

From the installed wheel: `tests/integration/test_examples_installed.py` (the window, the
tabs and a profile loaded from a settings file). The behaviour of every tab:
`tests/ui/test_workspace_b_native.py`, `tests/unit/test_workspace_b.py`.
