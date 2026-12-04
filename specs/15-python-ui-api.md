# 15 — Public Python UI API

## Required developer contract
Use PascalCase components, snake_case keyword arguments/properties, typed constructors and typed event payloads, sensible defaults; docs and IDE completions match actual runtime. Canonical component names frozen in P00/P01. Support context-manager and explicit children composition without double attachment (detached construction/explicit reparent rule; reject cycles or ambiguous ownership). `ui.Application(title=..., width=..., height=..., theme="system", **supported_core_options)` exposes `page(route)`, `run/start/shutdown/request_stop`, `native`, `window(...)`, `batch()`, `add_css_file()`, `add_js_module()`. Async facade mirrors native async lifecycle. Route/navigation local (hash or runtime-compatible routing verified on reload); define initial route and missing-route handling, no external server. Window builder integrates existing `ManagedWindow`. App construction never creates processes or downloads on import. Explicit native handle access for advanced usage.

```python
from neutralino import ui
app = ui.Application(title="Inventory", theme="system")
with app.page("/"):
    with ui.Stack(gap="md"):
        name = ui.TextInput(label="Name", value="", required=True)
        status = ui.Text("Ready")
        def save():
            status.text = f"Saved {name.value}"
        ui.Button("Save", on_click=save)
if __name__ == "__main__":
    app.run()
```
This is the target API, not existing code. `.value` means latest committed value per input synchronization policy; a form's event snapshot is authoritative for submissions. Provide async explicit fresh-value access and sync wrapper that refuses wrong loop context. Default change policy for text is debounced or blur, documented; example Save must flush/obtain current input (either change on blur before click with ordered delivery, or explicit form submission). Test rapid typing + immediate button click; do not imply `.value` is synchronous DOM access.

Component base: read-only `id`, typed `update(**props)` atomic, `visible`, supported `enabled`/`disabled` consistent (no meaningless disabled on static components), `remove`, `on(event, handler)` returns disposable subscription, `classes`, `styles`, `children` read-only view, explicit attach/remove/reparent with ownership checks. Container context manager. Typed setters validate and enqueue mutations; disposal rejects further updates. Distinguish undefined/default vs explicit null. No untyped `Any` public blanket. `ui.State[T]` stores ordinary value, explicit subscribe/unsubscribe, `bind_value` and one-way transforms, equality/no infinite loop, unsubscribe on disposal. Optional simple state persistence via app settings helper, not mandatory reactive framework.

Event callbacks: support no-arg action, typed event argument, async or sync, deterministic signature validation, no catching TypeError to guess signatures; use existing context/cancellation. Event errors isolated, sanitized and reported. Forms: names/IDs, required/disabled/read-only, nested/repeated fields, server validator (sync/async), field/global errors, reset, dirty, submission loading state, validation on configured trigger, concurrent submit policy. Client validation advisory; server authoritative. Bindings support programmatic updates without echo events. Explicit form snapshot API.

Theme: light/dark/system, tokens for color/spacing/radius/typography, custom palette and scoped styles; system preference listener disposed. CSS classes/styles supported; custom CSS loaded only from trusted local files. Accessibility labels, keyboard navigation, focus restoration, disabled semantics, ARIA, contrast and reduced motion. Error boundary per window, notification/toast, confirmation modal, long-running progress/cancel. Desktop helpers: file/folder selection with validated filters, native notification/clipboard/tray/menu where supported, app data/config/cache/log directories per OS, atomic JSON settings, optional window geometry persistence; use native API, don't duplicate entire native surface. Provide exact docs on platform differences and safe external URL open. No hidden network or global singleton.

Stable API manifest and generated references include names, signatures, types, defaults, supported events, slots, minimum version, examples, platform caveats. Deprecate rather than break where feasible; release version and migration notes consistent. Public API test from clean wheel, no imports from private renderer internals.
