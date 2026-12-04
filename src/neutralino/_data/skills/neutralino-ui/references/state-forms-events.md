# State, forms, validators and events

## `ui.State`

A plain observable value with explicit subscriptions; no reactive framework.

```python
from neutralino import ui

count: ui.State[int] = ui.State(0)
label = ui.Text()  # inside `with app.page(...)` in a real app
count.bind(label, "text", lambda n: f"clicked {n}")  # one-way, now and on every change
double = count.derive(lambda n: n * 2)  # read-only computed state
slow = count.debounced(300)  # follows after 300 ms of quiet (also .throttled)
sub = count.subscribe(lambda n: print(n))  # returns a Subscription; sub.dispose()
count.set(1)  # equal values do not notify
```

- `bind_value(input)` keeps an input's `value` and the state in sync both ways without echo loops.
- Bindings end when the component is removed or the subscription is disposed.
- A state set from inside its own subscriber (or from another thread while subscribers run) is delivered to every subscriber after the current round, without recursion; subscribers that never converge raise `RuntimeError` after 100 rounds.
- `state.persist(app.settings, "key", decode=fn)` loads the stored value and writes every change
  to the atomic JSON settings file; `decode` validates what was read (a raising `decode` ignores the
  stored value and keeps the current one). Values must be JSON.
- Source: `examples/patterns/python_push.py` (bind + background task), `persistence.py` (persist).

## Input values and sync policy

`input.value` is the last *committed* value. The page keeps the draft while the user types and
commits it per `sync`: `change` (every change), `debounce` (after a pause, on blur and before any
action), `blur` (on blur, Enter and before any action or submit). Assigning `input.value` from
Python wins and drops older pending edits. Fresh draft: `await input.fetch_value()` in async code,
`input.get_value()` on a worker thread. A `ui.Form` submission always carries the current drafts.

## Forms

```python
from neutralino import ui
from neutralino.ui import validators as v

with ui.Form(on_submit=lambda ev: print(ev.values)) as form:
    ui.TextInput(name="email", label="E-mail", validator=v.all_of(v.required(), v.email()))
    ui.PasswordInput(name="pw", label="Password", validator=v.length(min=8))
    ui.PasswordInput(name="again", label="Repeat", validator=v.matches_field("pw"))
    with ui.Field(name="address", legend="Address"):
        ui.TextInput(name="city", label="City")
    ui.Button("Create", type="submit")
```

- Fields are the named value components inside the form. `ui.Field` scopes and `ui.FieldList`
  items prefix names: values arrive nested (`ev.values["address"]["city"]`), errors are keyed by
  path (`"address.city"`, `""` is the form-level error).
- Submit validates: types, `required`, each field `validator` (`validator(value)` or
  `validator(value, values)`, sync or async, returning `None`, a string or `ui.FieldError`), then
  `Form(validate=fn)`. Errors go back to the fields; `on_submit` runs only for valid input.
  Hidden fields (`form.show_when(component, lambda values: ...)`) are neither validated nor submitted.
- Concurrent submissions of one form are rejected; an async `on_submit` can be cancelled with
  `form.cancel_submit()` (a sync handler's result is discarded).
- Also: `form.values()`, `await form.snapshot()` (fresh drafts), `form.dirty`, `form.reset()`,
  `form.set_errors({...})`, `form.clear_errors()`.
- Validators in `ui.validators`: `required`, `not_empty`, `length`, `email`, `url`, `matches`,
  `integer`, `range`, `one_of`, `matches_field`, `all_of`. They are plain data and also usable in
  server-driven schemas: `ui.Form.from_schema(schema, actions=...)` (see
  `examples/patterns/dynamic_form.py`; invalid schemas raise `ui.schema.SchemaError`, and
  `submit_action` must name a registered action; nothing in a schema is evaluated).
- Client-side validation is advisory; Python is authoritative.

## Events and handlers

- Subscribe with the `on_<event>` keyword or `component.on("event", handler)` (returns a
  disposable subscription).
- A handler takes no argument or one typed event: `ui.Event` (`name`, `sender`, `payload`),
  `ui.ChangeEvent` (`value`, `previous`), `ui.SubmitEvent` (`values`), `ui.TableEvent`,
  `ui.RowActionEvent`, and the schedule/filter events. The arity is checked deterministically; there
  is no `TypeError` guessing.
- Sync handlers run on worker threads, coroutines on the loop.
- **Ordering (ADR-018 Amendment 5):** handlers of one (handler, sender, event name) run one at a time
  in event order; handlers of other components or events run concurrently. A slow handler delays only
  its own later events.
- Errors are isolated: logged, sanitised, and passed to `app.on_error(fn)` (`fn(window_session,
  exception)`); the UI keeps working.
- Rate limiting: `@ui.debounce(300)` (trailing) and `@ui.throttle(200)` (leading and trailing) wrap a
  handler; `.flush()` and `.cancel()` control a pending call.
- Window helpers inside handlers: `ui.current_window()` returns the `ui.Window` (`notify(...)`,
  `confirm(...)`, `navigate(route)`, `open_modal(...)`, `set_theme(...)`).
