---
name: neutralino-ui
description: Build a desktop UI in pure Python with neutralino.ui - typed components, page routes, State and bindings, forms and validators, events, themes, ui.blocks, permission profiles and local assets. Use it when writing or reviewing any Python-defined window; no Node.js or JavaScript is needed.
---

# neutralino-ui

`from neutralino import ui`. You build a tree of typed components in Python; the bundled
React/Mantine renderer draws it, and events come back as Python callbacks. The component names,
props and events are frozen contracts: look them up, never guess.

```bash
neutralino components list --json           # name, family, description
neutralino components describe DataTable    # props (kind, values), events, slots, examples
```

## Decision rules

- Python-only app: `ui.Application` (blocking, sync callbacks on worker threads) or
  `ui.AsyncApplication` (`await app.run()`, async callbacks on the loop). Pick async when handlers
  await native calls, timers or streams.
- Need a control that does not exist: `ui.CustomComponent` (see neutralino-frontend). Trusted markup
  you wrote: `ui.HtmlFile`; markup you did not write: `ui.Html(text)` (sanitised).
- Ready-made compositions (stats grid, settings panel, sidebar, users table, upload panel): `ui.blocks`.
- Table with more than a few hundred rows: `ui.DataTable(provider=...)` (see neutralino-app-patterns).
- Submitting several fields together: `ui.Form`; the submit snapshot is authoritative, not `.value`.
- Several values that must stay in sync with the UI: `ui.State`.

## Minimal app with a form and validators

```python
from neutralino import ui
from neutralino.ui import validators as v

app = ui.Application(title="Inventory", width=520, height=360, profile="restricted")


@app.page("/")
def home() -> None:
    def saved(ev: ui.SubmitEvent) -> None:  # runs only when validation passed
        status.update(text=f"Saved {ev.values['name']} x {ev.values['qty']}")

    with ui.Stack(gap="md", p="lg"):
        with ui.Form(on_submit=saved):
            ui.TextInput(
                name="name", label="Name", validator=v.all_of(v.required(), v.length(min=2))
            )
            ui.NumberInput(name="qty", label="Quantity", value=1, min=0)
            ui.Button("Save", type="submit")
        status = ui.Text("Ready", dimmed=True)


if __name__ == "__main__":
    app.run()
```

Pattern taken from `examples/patterns/sqlite.py` (Form + `on_submit` + `ui.SubmitEvent`) and the
`ui.validators` docstring. Validators are authoritative in Python; the page's checks are advisory.

## Core rules

- **Pages.** `with app.page("/"):` or `@app.page("/route")` builds one page per window. An unknown
  route shows a "Page not found" page. Routes are local; no server. Navigate with
  `ui.current_window().navigate("/x")`.
- **Props.** Snake_case keywords, typed and validated: `button.update(label="x", loading=True)`
  applies atomically; `comp.text = ...` sets one prop. `UNSET` (the default) means "not specified";
  disposed components reject updates. `with app.batch():` sends several changes as one patch.
- **Tree.** Context managers attach children; do not attach one component twice
  (`comp.move_to(parent)` reparents, cycles are refused). `comp.remove()` disposes it and its bindings.
- **`.value` is not DOM access.** It is the last committed value. Text inputs commit per their `sync`
  policy (`change`, `debounce`, `blur`); a click flushes pending drafts first. For exact submissions use
  a `ui.Form` (its snapshot carries the current drafts) or `await input.fetch_value()` /
  `input.get_value()` (worker threads only; it refuses the loop thread).
- **Handlers.** Sync or async; zero arguments or one typed event (`ui.Event`, `ui.ChangeEvent`,
  `ui.SubmitEvent`, `ui.TableEvent`, ...). The signature is checked once, not by catching `TypeError`.
  Handlers of one component and event run one at a time in event order (ADR-018 Amendment 5); different
  components run concurrently. A handler exception is isolated, sanitised and sent to `app.on_error`.
- **Threads.** Sync handlers run on worker threads: they may block and may call the blocking API.
  Async handlers run on the loop and must not block; the blocking facade raises `RuntimeError` when
  called from the loop thread instead of deadlocking. Page builders run on the loop thread too: fill
  data from blocking native calls in a sync callback or thread (`table.update(rows=...)`), or use
  `AsyncApplication`; `app.native` exists only after `start()`/`run()`.
- **Windows.** Routes take no parameters; `app.window("/folder", state={"path": p})` puts `state` into
  the new window's `Window.state` before its page is built (read it with `ui.current_window().state`).
- **Ready and testing.** `wait_for_window()` returns once the page has applied its first tree; real-input
  tests should wait for it. Recipe and limits: docs `ui.md`, "Testing your app on the real runtime".
- **Forms.** Names make fields; `ui.Field` and `ui.FieldList` nest paths (`address.city`, `lines.0.qty`).
  Submit validates types, `required`, field validators, then `Form(validate=...)`; concurrent submits
  of one form are rejected; `form.reset()`, `form.dirty`, `form.set_errors(...)`.
- **Permissions.** `profile="restricted"` (default of the templates), `"trusted"` (adds typed desktop
  helpers), `"custom"` + `native_allow_list=[*ui.profile_routes("restricted"), "os.open"]`. A fixed
  profile together with `native_allow_list=` is refused (`ValidationError`).
- **Local files.** `app.add_css_file`, `add_js_module`, `add_asset`, `add_asset_dir`: relative to the
  file that created the application, no `..`, inside the app dir or `asset_roots=[...]`; files inside
  the installed package are refused.

## Pitfalls

- Reading `.value` right after typing in a `debounce`/`blur` input can return the older value.
- Setting a `State` inside its own subscriber is not recursive: the new value is delivered to every subscriber after the current round. Subscribers must converge (clamp, not increment); 100 rounds raise `RuntimeError`.
- Dialogs, clipboard, notifications need the matching routes: `profile="trusted"` or `ui.desktop_routes(...)`.
- Server-driven forms (`ui.Form.from_schema`) bind events only to registered actions; schemas cannot
  create `CustomComponent` or trusted HTML.

## References

Paths written `examples/...` in this skill are in the framework's source repository only; the wheel ships the
apps that `neutralino examples list` shows (`neutralino examples export NAME DIR`).

- [references/components-and-tree.md](references/components-and-tree.md): finding components, families, composition, props/events, charts, tables.
- [references/state-forms-events.md](references/state-forms-events.md): `ui.State`, bindings, forms, validators, event ordering, `ui.Settings`.
- [references/themes-profiles-assets.md](references/themes-profiles-assets.md): `ui.theme`, `ui.blocks`, profiles, asset roots, desktop helpers.

Runnable examples: `neutralino examples export <name> <dir>` (`neutralino examples list` shows the
current names); repository paths `examples/patterns/*.py` and `examples/workspace/<name>/app.py`.
