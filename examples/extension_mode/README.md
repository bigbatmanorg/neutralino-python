# Extension mode

The runtime owns the process tree: it reads `neutralino.config.json`, starts `backend/main.py` as an extension (the `extensions[].command`), and passes the connection bootstrap on its stdin. `backend/main.py` is the third example of `specs/12-language-implementation.md`, unchanged.

```bash
uv run neutralino runtime install
# uv run puts the project's virtualenv first on PATH, so "python3" in the
# extension command resolves to an interpreter that has neutralino installed.
uv run sh -c '"$(neutralino runtime path)" --path=examples/extension_mode --res-mode=directory'
```

The Python extension serves `calculate` until the runtime closes the connection, then exits. It never stops the runtime itself. The window's close button exits the runtime (`exitProcessOnClose` defaults to true). Avoid `Neutralino.app.exit()` in window mode on Linux: the pinned runtime crashes instead of exiting (ADR-005).
