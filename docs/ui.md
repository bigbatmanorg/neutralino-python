# Python UI (`neutralino.ui`)

Build a desktop window in Python only: a typed component tree that the bundled React/Mantine
renderer draws, events that come back as Python callbacks. No Node.js is needed to develop, run or
build. The complete list of components, props, events and slots is the generated reference
`reference/components.md` of the installed docs (also `neutralino components list` and
`neutralino components describe NAME`).

```python
from neutralino import ui

app = ui.Application(title="Inventory", width=520, height=320, profile="restricted")


@app.page("/")
def home() -> None:
    with ui.Stack(gap="md", p="lg"):
        name = ui.TextInput(label="Name", value="")
        status = ui.Text("Ready")

        def save() -> None:
            status.text = f"Saved {name.value}"

        ui.Button("Save", on_click=save)


if __name__ == "__main__":
    app.run()
```

## Application and pages

`ui.Application` (blocking) and `ui.AsyncApplication` (`await app.run()`) wrap the core application
(`app.native`, see [guide.md](guide.md)). Constructor: `title`, `width`, `height`,
`theme="system"`, `app_id`, `icon` (a PNG path, or `False` for none; default: `[app].icon` or a
generated icon, see [packaging.md](packaging.md#application-icon)), `remember_geometry`, `profile`, `native_allow_list`, `asset_roots`,
`ui_limits`, plus the core options (`resources`, `config`, `limits`, ...). Constructing creates no
process and downloads nothing.

- `app.run()` blocks until the window closes; `start()`, `shutdown()`, `request_stop()` as in the core
  application. `app.expose()` registers functions a page or custom component can call
  (neutralino RPC).
- **Pages**: `with app.page("/"):` or `@app.page("/route")` builds the tree for a route, once per
  window. Routes are local; an unknown route shows a "Page not found" page. Move with
  `ui.current_window().navigate("/other")`.
- **Windows**: `app.window("/route", title=..., width=..., height=..., state={...})` opens another
  window; `app.main_window` is the first. Routes take no parameters (`/folder?path=x` is refused):
  pass what the window should show as `state=`, which is in its `Window.state` before its page is
  built, and read it in the builder with `ui.current_window().state`. A `ui.Window` has `notify`,
  `confirm`, `open_modal`, `navigate`, `set_theme`, `set_title`, `set_fullscreen`, `set_icon`,
  `state` (free per-window dictionary), `close()` (a secondary window stops; the main window stops
  the application, as when the user closes it) and `native` (the core window).
- **Batching**: `with app.batch():` applies several component changes as one patch: nothing is sent to any window of that application until its outermost batch ends (other applications in the same process are not held back). Blocking calls inside a batch still work.
- **Patch recovery**: a failed or rejected patch is retried as one fresh snapshot after a backoff
  (`ui.UiLimits(patch_backoff=0.1, patch_backoff_max=5.0)`, doubling). After `patch_retries`
  (default 5) failures in a row the window is stalled (`window.session.stalled`, `patch_state`,
  `stats["stalls"]`; logged once as an error): it stops sending until the page reloads or
  resyncs, then gets a fresh snapshot.
- **Callbacks**: sync callbacks run on worker threads (they may block), async callbacks on the event
  loop. The blocking facade raises `RuntimeError` instead of deadlocking when a blocking call is made
  from the loop thread.
- **Page builders run on the event-loop thread** (sync or async): a blocking native call there
  (`app.native.filesystem.read_directory(...)` with the blocking `Application`) raises that
  `RuntimeError`. Build the tree with placeholders and fill it from a sync callback or a thread
  (`table.update(rows=...)`), or use `AsyncApplication` and `await` the call. `app.native` exists
  only after `start()`/`run()`; touching it at import time raises `StartupError`.

## Components and the tree

PascalCase classes, snake_case keyword arguments, typed and validated against the contract (`UNSET`
means "not specified"; `None` is an explicit null only where the contract allows). Every component
has `id`, `visible`, `classes`, `styles`, `aria_label`, `update(**props)` (atomic), `on(event,
handler)` (returns a disposable subscription), `remove()`, `children`, `focus()`.

```python
from neutralino import ui

app = ui.Application(title="Tree", profile="restricted")
with app.page("/"):
    with ui.Stack(gap="sm") as stack:  # children attach to the innermost open container
        ui.Title("Items", order=3)
        ui.Button("Add")
with ui.detached():  # constructed without attaching
    note = ui.Text("later")
note.move_to(stack)  # explicit reparent; a component has one parent
```

Cycles and double attachment are refused. A removed or disposed component rejects further updates.
`ui.DataTable(provider=...)` serves big tables in bounded pages; `ui.CustomComponent` mounts your own
JavaScript or React adapter ([custom-components.md](custom-components.md)).

Style props (`p`, `m`, `w`, `h`, `c`, `fw`, `bg` ...) exist only on the components whose contract
lists them (`Paper` has `w`, `Select` has not); `neutralino components describe NAME` prints the
props and, under `keywords:`, every other keyword the class takes (`on_<event>` handlers, `sync`,
`validator`, `styles` ...). `styles={...}` sets inline CSS on any component.

DataTable details: an editable column's cell enters edit mode on double-click (or Enter/F2 when
focused); Enter or leaving the cell commits (`on_cell_edit`), Escape cancels. A provider receives
`TableQuery.filters` as `{column key: string}` for both `text` and `select` filters (columns
without a value are absent). Row actions show on every row; decide in the handler what an action
means for that row.

### Testing your app on the real runtime

`await app.wait_for_window()` (blocking: `app.wait_for_window()`) returns once the page has
applied its first tree, so the UI is ready for input; before that a click on the native window can
land on the loading spinner and be lost. `Window.on_environment_change(handler)` fires on that first
report and later changes. Run the app on a private display (`Xvfb -displayfd`, `GDK_BACKEND=x11`,
a private `HOME`/`XDG_*` and `NEUTRALINO_RUNTIME` pointing at the installed runtime), drive it with
real input (`xdotool`; without a window manager call `windowfocus` before typing) and assert on
effects you can observe from Python: component values (`await comp.fetch_value()`), your own data
files and logs. There is no public API to inject a page event from Python.

## State and binding

`ui.State[T]` is an observable value with explicit subscriptions, not a reactive framework.

```python
from neutralino import ui

count: ui.State[int] = ui.State(0)
label = ui.Text()
count.bind(label, "text", lambda n: f"clicked {n}")  # one way, now and on every change
count.set(1)  # equal values do not notify
```

`bind_value(input)` keeps an input and a state in sync both ways without echo loops; `derive`,
`debounced`, `throttled` return read-only states; `persist(app.settings, "key", decode=fn)` saves every
change to the atomic JSON settings file. Bindings end when the component is removed or the subscription
is disposed.

**`.value` is the last committed value, not live DOM access.** Inputs commit per `sync`: `change`,
`debounce` (after a pause, on blur and before any action) or `blur`. Assigning `value` from Python wins
and drops older pending edits. A fresh draft: `await input.fetch_value()` (async code) or
`input.get_value()` (worker threads; refuses the loop thread). A form submission always carries the
current drafts. A click flushes pending drafts before the click event, so reading `.value` in a
button's `on_click` (as the `python-ui` template does) sees what was typed; the warning is about
reading it at other moments (timers, other windows, `on_change` of a different input).

## Forms and validators

```python
from neutralino import ui
from neutralino.ui import validators as v

with ui.Form(on_submit=lambda ev: print(ev.values)):
    ui.TextInput(name="email", label="E-mail", validator=v.all_of(v.required(), v.email()))
    ui.PasswordInput(name="pw", label="Password", validator=v.length(min=8))
    ui.PasswordInput(name="again", label="Repeat", validator=v.matches_field("pw"))
    ui.Button("Create", type="submit")
```

- Fields are the named value components inside the form; `ui.Field` and `ui.FieldList` nest paths
  (`address.city`, `lines.0.qty`). Hidden fields are neither validated nor submitted
  (`form.show_when(component, lambda values: ...)`). Overlapping paths (a field `a` next to
  `a.b`, a field `lines.x` or `lines.0` beside a FieldList `lines`) raise `ValidationError` naming
  both paths.
- Submit validates types, declared constraints (`min`/`max`, `max_length`, date bounds, FieldList
  `min_items`/`max_items`), `required`, field validators (`validator(value)` or `validator(value,
  values)`, sync or async, returning `None`, a string or `ui.FieldError`), then `Form(validate=fn)`,
  commits all values atomically and calls `on_submit` with a `ui.SubmitEvent` (`values` nested by
  path). Errors go back to their fields. Python is authoritative; client checks are advisory. With
  `validate_on="change"` only the newest validation of a field is applied (an older, slower result
  is discarded).
- One submission per form at a time; `form.cancel_submit()` stops an async `on_submit`. Also
  `form.values()`, `await form.snapshot()`, `form.dirty`, `form.reset()`, `form.set_errors({...})`.
- Rules: `required`, `not_empty`, `length`, `email`, `url`, `matches`, `integer`, `range`, `one_of`,
  `matches_field`, `all_of`. Server-driven forms: `ui.Form.from_schema(schema, actions=...)`
  (nothing in a schema is evaluated; `submit_action` must name a registered action).

## Events and handlers

Subscribe with `on_<event>=` or `component.on("event", handler)`. A handler takes no argument or one
typed event (`ui.Event`, `ui.ChangeEvent` with `value` and `previous`, `ui.SubmitEvent`,
`ui.TableEvent`, `ui.RowActionEvent`, ...); the signature is checked, not guessed by catching
`TypeError`. Sync or async.

**Ordering (ADR-018, Amendment 5).** Handlers of one (handler, sender, event name) run one at a time in
event order, sync handlers on worker threads and coroutines on the loop; handlers of other components or
events run concurrently. This is the same guarantee as core event subscriptions ([guide.md](guide.md)).
A handler exception is isolated, sanitised and passed to `app.on_error(fn)` (`fn(window, exception)`);
the UI keeps working. `@ui.debounce(300)` and `@ui.throttle(200)` limit a handler's rate.

## Themes

```python
from neutralino import ui

app = ui.Application(title="Themed", theme=ui.theme(color_scheme="dark", primary_color="teal"))
app.set_theme(ui.theme(color_scheme="light"))  # all windows; Window.set_theme for one
```

`theme` is `"system"` (default), `"light"`, `"dark"` or a mapping from `ui.theme(...)`, which validates
`color_scheme`, `primary_color`, `radius`, `font_family`, `font_family_monospace`, `colors` (name to ten
shades), `spacing`, `font_sizes`, `reduced_motion`. `classes=` and `styles=` work on any component;
stylesheets come only from your own local files (`add_css_file`).

## Ready-made blocks

`ui.blocks` holds typed compositions that own their children and expose typed props and events:
`StatsGrid`/`StatItem`, `SettingsPanel`/`SettingSpec`, `Sidebar`/`NavItem`, `UsersTable`, `TableBlock`,
`UploadPanel`, `EmptyState`, `DashboardGrid`, `Header`, `Footer`, `FilterPanel`,
`TerminalPanel`, `ProcessOutput` and more
(`dir(ui.blocks)`). Example: `ui.blocks.StatsGrid([ui.blocks.StatItem("orders", "Orders", 42)], cols=3)`.

## Profile: native permissions

`profile=` fixes the runtime's `nativeAllowList` for the page and for Python's own native calls (one
policy, ADR-006). It is not a sandbox for Python.

| Profile | Allows |
|---|---|
| `"restricted"` | what the UI engine needs: `app.broadcast`, `app.exit`, `extensions.dispatch`, `extensions.getStats`, `window.setTitle` (template default) |
| `"trusted"` | `restricted` plus the typed desktop helpers (`ui.desktop_routes()`): dialogs, notifications, clipboard text, `os.open`, window geometry, full screen, icon. No `os.execCommand`, `spawnProcess`, `filesystem.*`, `storage.*`, `computer.*` |
| `"custom"` | exactly `native_allow_list=`, or `"*"` |

```python
from neutralino import ui

app = ui.Application(
    profile="custom",
    native_allow_list=[*ui.profile_routes("restricted"), "os.open"],
)
```

A fixed profile together with `native_allow_list=`, or with a config that sets its own lists, is a
`ValidationError`. Without a profile the core rules apply (docs/security.md). Desktop helpers
(`open_file`, `save_file`, `message_box`, `clipboard_text`, `app.settings`, `app.paths`) are described in
[desktop-helpers.md](desktop-helpers.md).

## Local assets

```python
from neutralino import ui

app = ui.Application(title="Assets", asset_roots=["../shared"])
```

`app.add_css_file`, `add_js_module`, `add_asset` and `add_asset_dir` copy your own files into a per-user
staging directory and serve them locally (never from a CDN). Relative paths start at the directory of the
file that created the application and may not contain `..`; the real path must lie in that directory or in
`asset_roots`; files inside the installed package are refused; at most 64 MiB each. Rules and the custom
component adapters: [custom-components.md](custom-components.md).

## Where to look next

- Component reference: `reference/components.md` (generated), `neutralino components describe NAME`.
- Native API from Python: [guide.md](guide.md); permissions: [security.md](security.md).
- Examples: `neutralino examples list`, `neutralino examples export NAME DEST`; repository
  `examples/patterns/` and `examples/workspace/`.
- Packaging and updates: [packaging.md](packaging.md), [updates.md](updates.md).
- Terminals and running programs (`ui.Terminal`, `ui.blocks.TerminalPanel`,
  `ui.blocks.ProcessOutput`, `neutralino.process`): [terminal.md](terminal.md).
- Text that arrives while it is produced (`ui.StreamingText`, `ui.StreamingMarkdown`), logs
  (`ui.LogViewer`) and HTTP event streams (`neutralino.streaming`): [streaming.md](streaming.md).
