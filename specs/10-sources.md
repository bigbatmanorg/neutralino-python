# Upstream references and research boundary
Verified documentation on 2026-12-03; pin source commits and artifacts in Phase 0 rather than treating mutable docs as exact versioned wire schemas.
- https://neutralino.js.org/docs/how-to/extensions-overview/ — both extension startup models, stdin and auth export, native request example; runtime does not guarantee killing extensions on exit.
- https://neutralino.js.org/docs/contributing/architecture/ — router/server and native API architecture.
- https://neutralino.js.org/docs/api/overview/ — native permissions and official client.
- https://neutralino.js.org/docs/configuration/neutralino.config.json/ — config, native permissions, mode options and auth.
- https://neutralino.js.org/docs/cli/internal-cli-arguments/ — runtime flags.
- https://neutralino.js.org/docs/api/window/ — process-based window.create, DOM drag boundary.
- https://neutralino.js.org/docs/api/extensions/ — dispatch, broadcast and stats; official JS queues dispatch before connection.
- https://neutralino.js.org/docs/api/events/ — upstream native/client event payloads.
- https://neutralino.js.org/docs/api/error-codes/ — native codes.
- https://neutralino.js.org/docs/api/updater/ — client-based update mechanism.
- https://neutralino.js.org/docs/release-notes/framework/ and https://neutralino.js.org/docs/release-notes/client-library/ — v6.11.0 baseline; verify artifact release independently.
- https://github.com/neutralinojs/neutralinojs and https://github.com/neutralinojs/neutralino.js — authoritative source and releases, tests, registry, client and type declarations.
- https://neutralino.js.org/docs/distribution/overview/ — official distribution mechanisms and supported binaries.
- https://github.com/hschneider/neutralino-ext-python and https://github.com/lgonlop928/neutralino-ext-dotnet — historical community references; optional review, not dependencies.
- https://github.com/neutralinojs-community/node-neutralino — backend-driven architecture reference; not dependency.

Known unknowns: exact pinned native method inventory, response envelope, internal route names, version-specific permission behavior for extensions, external extension registration without duplicate spawning, per-platform auth export/path behavior, and exact client transforms must be proven in Phase 0. No upstream source checkout, binary execution, API-count verification or platform tests were performed in preparing this specification. RPC, launcher interface, limits, packaging commands and test gates are proposed SDK design, not claims about existing upstream features. If upstream contradicts a design detail, record ADR with evidence and adapt minimally while preserving requirement intent. Do not fork upstream or weaken security to satisfy tests.
