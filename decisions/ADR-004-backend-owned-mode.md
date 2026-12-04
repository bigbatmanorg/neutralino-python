# ADR-004 Backend-owned mode: command-less extension registration

Status: accepted (2026-12-03)

## Question
Can an external process connect as an extension without the runtime spawning a duplicate backend?

## Evidence
- Source: `extensions_loader.cpp` `init()` calls `loadOne(id)` for every entry with an `id`, and spawns a process only when `command`/`command<OS>` is present. `neuserver.cpp` `handleValidate` admits `?extensionId=<id>&connectToken=<t>` iff the id is loaded and the connect token matches, and only from Host `localhost`/`127.0.0.1` (non-cloud).
- Capture (`reports/p00-probe-results.json`): with `"extensions":[{"id":"org.neutralinopython.probe.backend"}]` the external connection is accepted; the only runtime children are WebKit's own processes; `extensions.getStats` reports the id loaded and connected. Unknown id, wrong or missing connect token, spoofed Host -> HTTP 400. A foreign `Origin` header is **not** checked.

## Upstream quirk
A second connection with the same extension id replaces the first in the routing table: dispatches go to the newer socket, the older socket can still make native calls, and when either closes the id is reported as disconnected. Two backends must never share an id.

## Decision
Backend-owned launch (`Application`):
1. Create a private instance root (`0700`) per launch; copy or generate `neutralino.config.json` there, preserving every unknown key, and apply only the overrides listed in `contracts/config.json` (`sdk_backend_owned_overrides`), adding a unique extension id `org.neutralinopython.<random>` with no command.
2. Start the binary with `--path=<instance root>` and the resource directory flags; no global chdir.
3. Poll `<root>/.tmp/auth_info.json` with a monotonic deadline; accept only a complete JSON object newer than the launch and inside the private root.
4. Connect with the unique id; READY only after `extensions.getStats` answers and lists the id as connected.
No fallback design is needed because the behaviour is proven; if a future upstream removes command-less loading, the inventory diff fails CI first.

## Consequences
Resources are served from the user's directory via `--path` + `documentRoot`/`resourcesPath` set in the instance config (see ADR-010 for layout). The frontend companion targets the SDK id, which the SDK injects through the `globalVariables` config (`NL_PYTHON_EXTENSION_ID`) so pages need no hard-coded id.
