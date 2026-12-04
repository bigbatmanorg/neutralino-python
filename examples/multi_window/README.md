# Multi-window

`spec_example()` is the second example of `specs/12-language-implementation.md`, unchanged. `main()` then opens a main window and a settings window. Each window is a separate runtime process with its own session (ADR-008); both call the same Python functions, and `ctx.window` tells them apart. Changing the theme in one window notifies every page. Closing the settings window leaves the main window running; closing the main window stops the app and its owned windows.

```bash
uv run python examples/multi_window/app.py
```

Storage note: with the SDK default `storageLocation: "system"`, all windows of one `applicationId` share `Neutralino.storage`.
