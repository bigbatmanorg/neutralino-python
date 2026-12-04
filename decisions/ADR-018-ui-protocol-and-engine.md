# ADR-018 Python UI engine and UI protocol v1

Status: accepted (2026-12-04, P00 gate). Evidence: `reports/consolidation/P00.md`.

## Context
Spec 13–15 require Python-defined desktop UI on top of the unchanged SDK: one
package, existing RPC as the only channel, per-window isolation, Python-owned
state with frontend-owned drafts, bounded queues, no extra server.

## Decision
1. **Facade by composition.** `neutralino.ui.Application` / `AsyncApplication` own one core
   `neutralino.Application` / `AsyncApplication` (`.native`) and one `UiCore`. No second
   lifecycle: `run/start/shutdown/request_stop` delegate to the core app.
2. **Transport.** Only SDK RPC v1. Reserved method namespace `ui_internal.`:
   page→Python `hello, events, submit, query, resync, dispose`; Python→page
   `patch, command` (reverse invoke to one peer). Protocol version `PROTOCOL_VERSION = 1`;
   a mismatch fails the hello with `UNSUPPORTED` and the page shows the diagnostic.
3. **Window identity** comes from the verified RPC context: the session endpoint (one per
   runtime/window) plus peer id. Secondary windows carry a random token in the page URL
   (`/index.html?w=<token>`) that is bound to the first endpoint that presents it; the main
   window is the core app's own endpoint. Payload ids are never trusted for routing.
4. **Generations and revisions.** Each hello = new generation and full snapshot. Python
   numbers patches (`base`→`revision`); the page applies a patch only on its current
   base (a `snapshot` op is accepted on any base). Mismatch, apply failure or patch error
   → Python sends one fresh snapshot. Events/submits/queries of other generations or
   peers are rejected (`stale`).
5. **Queue.** All tree mutations take one re-entrant tree lock and queue: structural ops
   (`insert, remove, move, route, theme`) in order, coalesced `set` per node, merged
   bounded `append` per node. One patch in flight per window (natural batching).
   Over `UiLimits.max_pending_ops` the queue is dropped for a snapshot (backpressure).
   Callable from any thread; flush runs on the core loop. Nothing blocks the loop.
6. **Values.** Inputs keep a draft in the page; commit policy per contract
   (`change`/`debounce`/`blur`); an ordered outbox flushes pending commits before any
   action event. Python value assignment bumps `vrev`; the page replaces its draft and
   drops older edits, Python rejects stale `vrev` commits. Client commits are stored
   without echo. Form submit sends the complete draft snapshot; Python validates
   (field validators, form validator) and commits atomically or returns field errors.
7. **Callbacks.** 0 or 1 positional argument (deterministic signature check). Async →
   task on the loop; sync → `ExecutionEngine` worker thread; contextvar current window.
   Failures are logged with traceback; the page gets a sanitized notice (type + handler).
   Window close cancels its tasks.
8. **Tables/charts.** Tables page through a provider (`TableQuery` offset/limit/sort/
   search/filters); only the requested window travels. Charts keep bounded history
   (`max_points`) and stream coalesced appends.
9. **Commands** (Python→page) are an allowlist: focus, blur, select, scroll_into_view,
   reset, get_value, notify, clipboard, custom. No eval anywhere.

## Consequences
* Measured on this machine (`reports/consolidation/p00/perf.json`): click→render p50 51 ms;
  with 100 ms injected per hop typing stays one frame (16 ms) and only the round trip
  grows; 1000 property edits → 1 patch; 10k chart samples → 1 patch.
* Round-trip latency is dominated by the runtime's per-hop latency (ADR-013); UI design
  keeps typing, focus, hover and drafts local.
* Pages built with `with app.page()` belong to the main window; builders (`@app.page`)
  build one tree per window.

## Amendment 1 (P02, 2026-12-04) — local routing and event payloads

- Routing stays Python-authoritative and needs no new wire method. The page mirrors the route in `location.hash` (`#/route`; `replaceState` on first load, `pushState` on later route ops). A hash change (back/forward, `#/route` links, typed hash) is sent as the existing `ui_internal.events` event `navigate` on the page root (`Page.EVENTS`, typed `value: string`). Python validates the route and navigates; an invalid route is refused and the current route is re-sent so the hash is corrected. Reload keeps the Python route.
- `ROUTE_RE` now rejects empty, `.` and `..` segments (`/a//b`, `/../x`); logical routes are not file paths.
- Contracts may declare `events[].payload` (`kind`, `extract`): the renderer sends `{value}` extracted from the React callback; Python converts it with the declared kind and rejects other keys. Untyped events keep passing their payload object.
- `renderer.compose` (`[[wrapper | null, slot], ...]`) renders compound parts (e.g. `MenuTarget`/`MenuDropdown`) from named slots without per-component adapters.
- Value commits from the page are re-checked against declared `max_length`/`min`/`max` props on the Python side (client checks are advisory).

## Amendment 2 (P03.06, 2026-12-04) — window behaviours (hooks coverage)

No new wire method, op or transport; the protocol version stays 1.

- **Page → Python reports** use the existing `ui_internal.events` on the page root (like `navigate`). `Page.EVENTS` gains `environment_change` (value: `{color_scheme, system_color_scheme, reduced_motion, visible, online, languages, viewport: [w, h], orientation}`, all keys required, strictly validated into `ui.Environment`) and `idle_change` (value: bool). The renderer reports the environment once per page load when the session is ready and again on changes (matchMedia `prefers-color-scheme` / `prefers-reduced-motion`, `visibilitychange`, `online`/`offline`, `languagechange`, screen orientation, Mantine colour-scheme attribute, `resize` debounced 150 ms), only when the value differs. Reports are queued in order but do not commit pending input drafts early (`Session.report`). Listeners and timers are removed on `pagehide` and when the session goes stale. Python stores the last report per window (`Window.environment`, `Window.idle`) and dispatches to page handlers and window-level handlers (`Window.on_environment_change`, `Window.on_idle_change`, kept across routes). The first report of a new generation re-applies the window's idle timeout (reload).
- **Python → page commands** (allowlist in `_protocol.COMMANDS`, now enforced in `WindowSession.command`/`command_nowait`): `scroll_to {x, y, smooth}`, `idle_timeout {ms | null}`, `update_notification {id, ...}`, `hide_notification {id}`, `clean_notifications {}`, `navigation_progress {action: start|stop|set|increment|decrement|complete|reset, value?}`. `notify` accepts `id`, `autoClose`, `loading`, `withCloseButton`; `scroll_into_view` accepts `{smooth, align}` and works for any component. Fire-and-forget commands of one window are sent through one FIFO lock so they reach the page in call order. Renderer modules register extra command handlers with `Session.registerCommand`; unknown names are still refused by the page.
- **`title` op** (already in `OPS`) is now implemented: `Window.set_title` queues `{op: "title", title}` (document title) and calls the native `window.setTitle` of that window (main runtime or managed window's own runtime).
- **Overlay root**: `Page.SLOTS = ("overlays",)`. `Window.open_modal`/`confirm` mount real `ui.Modal` components there; on navigation the window's overlays move to the new page (one `remove` + the `route` snapshot), so modals stay open across routes. They are owned and disposed like any other component.
- **Native effects** use the existing SDK routes and the application's native allow list: `ui.desktop_routes("set_title" | "set_fullscreen" | "set_icon")`. `Window.set_icon` validates a local image (PNG/JPEG/ICO/BMP/GIF, ≤ 4 MiB, magic bytes) and copies it into the runtime's private instance root (the runtime reads icon paths relative to its app path).
- **Common props**: `visible_from` / `hidden_from` (enum `xs..xl`, wire `visibleFrom`/`hiddenFrom`) on every component (`Component._COMMON`, generated signatures).
- **Non-visual component** `ui.Hotkeys` (contract family `behaviours`, adapter `hotkeys` using `@mantine/hooks` `useHotkeys`): bindings are validated and normalised in Python; a `hotkey` event is accepted only for a currently bound hotkey.

## Amendment 3 (P04 data: P04.01 forms, P04.02 tables, P04.08 schemas, 2026-12-04)

No new wire method, op, command name or transport; the protocol version stays 1. (If parallel P04 branches also add an "Amendment 3", renumber at merge; the content is independent.)

- **Per-instance sync policy** (engine commit `61baf0a`): every value component accepts `sync` (`change | debounce | blur`, wire prop `sync`). The renderer uses it instead of the contract default unless the adapter itself is blur-only; the prop is not forwarded to Mantine. Drafts, the outbox and flush-before-action are unchanged.
- **`get_value` on a form** (engine commit `5d4732f`): the existing `get_value` command on a node rendered by the form adapter returns `{value: {component_id: draft, ...}}` (the same snapshot shape `submit` sends) so `Form.snapshot()` can read unsynced drafts without submitting. Other nodes are unchanged.
- **Form events**: `Form.EVENTS` gains `cancel` (the user pressed the Cancel button shown while a submission runs when `cancelable`) and `reset` (a `type="reset"` button; the page prevents the browser reset and Python restores initial values, rebuilds `FieldList` items and sends the existing `reset` command). Both are `always` events with empty payloads; Python ignores `cancel` when nothing is submitting.
- **New contracts** `Field` (adapter `fieldscope`), `FieldList` (adapter `fieldlist`; `always` events `add {}`, `remove {key}`, `move {key, index}` — Python validates key, index, `min_items`/`max_items` and the `addable`/`removable`/`reorderable` flags and builds items itself) and `FieldListItem`. The page never creates components; it only asks.
- **DataTable**: the selection event is `selection_change {keys}` (renamed from `selection`; the selection mode is enforced: `none` rejects, `single` accepts at most one key). `columns` and `row_actions` are allowlisted specs (`ui.Column`, `ui.RowAction`); `row_action` is accepted only for a declared action, `cell_edit` only on an `editable` column and is converted by the column `kind`, `sort` only on a `sortable` column. `TableQuery` is validated against the columns: unknown keys, sort on a non-sortable column, filters on columns without a filter or outside `options`, `search` > 500 chars and out-of-range offsets are rejected before the provider runs. New props `row_height` (virtual mode row height) and `caption`. Virtual mode reuses the existing `query` method (one request in flight, ≤ 8 cached blocks, settle 120 ms).
- **Server-driven schemas** (`ui.schema`) and **`ui.FilterPanel`** are Python-only: schemas build ordinary registered components after validation (size, depth, node count, string length, executable-string and unknown type/prop checks) and bind events only to registered Python actions; FilterPanel composes existing inputs and dispatches its `change` from Python (`wire_events()` is empty, page-sent events are rejected). Neither adds a payload or command.

## Amendment 4 (P04.04 dates/scheduler and P04 integration, 2026-12-04) — typed date values
- New prop kinds `dates`, `datetimes`, `schedule_events` (no new method or transport).
- Wire format: `date` as `YYYY-MM-DD`, `time` as `HH:MM[:SS]`, `datetime` as local wall
  time `YYYY-MM-DD HH:MM:SS` (space separator, as @mantine/dates/dayjs expect); aware
  Python values are converted to the component's `timezone` (or local) before sending.
  Ranges are 2-item lists, multiples lists.
- Components store wire values; `get_prop`/`.value`, `ChangeEvent.previous`, form
  validators, `Form.show_when` conditions, the form validator, `SubmitEvent.values`,
  `Form.values()` and `Form.snapshot()` expose typed Python values through the
  component's `_from_wire` hook. Submit converts snapshot values on the wire form and
  commits wire values (tested: `test_typed_date_values_reach_validators_conditions_and_handler`).
- Scheduler payloads (`ScheduleRangeEvent`, `ScheduleEventChange` with `accept()`,
  `ScheduleSlotEvent`) are typed events; visible-range providers bound what is sent.

## Amendment 5 (P06 gate tooling, 2026-12-04) — handler order

- Handlers of one (handler, sender, event name) run one at a time in event order, sync
  handlers still on `ExecutionEngine` worker threads and coroutines on the loop; handlers
  of other components or events run concurrently. Before this, sync handlers of successive
  events could finish out of order (a FloatingWindow `size_change` 285 logged after 300
  under load). Same guarantee as core event subscriptions (docs/guide.md). Test:
  `tests/unit/ui/test_ui_handler_order.py`.
