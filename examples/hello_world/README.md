# Hello World

`app.py` is the first example of `specs/12-language-implementation.md`, unchanged. The static page in `frontend/dist/` loads the pinned official client (`neutralino.js`) and the SDK companion (`python-bridge.mjs`), then calls `get_users` and streams `count`.

```bash
uv run neutralino runtime install
uv run python examples/hello_world/app.py
```

`frontend/dist/neutralino.js` and `python-bridge.mjs` are copies made with `uv run neutralino frontend export examples/hello_world/frontend/dist --with-client`.
