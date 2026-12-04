# Multi-window file manager: browse, edit, create and delete files under one root, one folder per window

A vanilla HTML/JS page (no build step, no Node.js) whose every operation is a Python
function calling the native `filesystem.*` wrappers: list, open, edit and save, new folder,
delete (after a `confirm()`). "Open folder in new window" asks Python to open the current
folder in another window (`app.windows.create`): its own runtime process and RPC session,
the same Python functions, closed together with the main window.

All paths are resolved under one root (a fresh temporary directory with sample files, or
`FILE_MANAGER_ROOT`); anything that escapes it is refused in Python. The backend's native
allow list names only the `filesystem.*` routes it uses. The page has a CSP that allows only
its own scripts. This example sets no `filesystemScopes`: a real application should also
set one in its config (upstream enforces it for the backend too, ADR-006, ADR-017).

## Run

```sh
neutralino runtime install                    # once: the pinned Neutralino runtime
python app.py                                 # prints: managing /tmp/file-manager-...
FILE_MANAGER_ROOT=$HOME/Documents python app.py
```

## Build

```sh
neutralino build                  # portable app in dist/<folder name>/, start it with run.sh
```

## Expected output

A window titled `File manager` listing the root (`docs`, `notes.txt` in the sample root)
with `Up`, `New folder`, an editor and `Save`. Clicking `docs` lists `readme.txt`;
`Open folder in new window` opens a second window titled `File manager: docs` that lists
the same folder. Closing the main window closes both.

## Test

From the installed wheel: `tests/integration/test_examples_installed.py` (main window lists
the root through Python; a second window opens on `docs` and lists it in its own session).
Keyboard-driven edit/save/new folder/delete: `tests/e2e/test_examples.py`.
