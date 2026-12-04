# Product scope and normative requirements
Status: approved design baseline, implementation not started. Baseline date 2026-12-03. Target official framework and JS client v6.11.0, subject to Phase 0 verifying both release artifacts independently. MUST = release requirement; SHOULD = default unless documented reason; MAY = optional. Requirement IDs are stable.

## Mission
Create a language-native SDK for complete access to unmodified Neutralinojs. Support both extension-hosted and backend-owned execution. Treat the upstream runtime as the native API authority and retain the official JS client for frontend operations. Provide independently installable, versioned packages; no dependency on the other SDK or NativeHTMLKit. A small dependency-free JS/TS companion is included for backend RPC only. A developer can build a frontend with arbitrary HTML/CSS/JS or React/Mantine/Svelte/Vue without a framework-specific adapter. No Node runtime, extra server, daemon, separate service, alternative webview, custom core fork, generic multi-language framework, widgets, plugin marketplace or arbitrary eval. Node is permitted as a development/build tool.

## Requirements catalog
| ID | Release requirement |
|---|---|
| R01 | Independently installable SDK, public API documentation, reproducible build and pinned upstream baseline |
| R02 | Every upstream native endpoint and official client method inventoried, mapped and tested; classify actual platform restrictions |
| R03 | Direct authenticated IPC from language runtime; raw call escape hatch; preserve upstream error data |
| R04 | Both startup modes, safe credential bootstrap, deterministic readiness and ownership-aware shutdown |
| R05 | Typed, idiomatic wrappers, all options, return types, binary codecs, events and configuration passthrough |
| R06 | Subscribe/unsubscribe/once/local dispatch/broadcast, native event payload fidelity, bounded queues |
| R07 | Explicit bidirectional RPC registration/invocation/discovery, ready handshake, notify, results and errors |
| R08 | Streaming, progress, cancellation, bounded concurrency and backpressure; no silent lost data |
| R09 | Multi-window process isolation, explicit targeting, focus/close and independent shutdown; no assumed in-process handles |
| R10 | Runtime acquisition, integrity pinning, offline support, doctor, scaffold, launch, build, controlled hot reload |
| R11 | Frontend companion ESM and TS declarations, plain HTML and compiled React integration; no runtime npm |
| R12 | Safe defaults, local-only IPC, no generic eval, explicit method allowlist, secrets redaction, security tests |
| R13 | Real native runtime verification, unit and fault injection tests, documented GUI/manual gates, platform matrix |
| R14 | Examples, interactive API Explorer, developer and release documentation, CI parity drift guard |
| R15 | Native app lifecycle, resources, dialogs, file/process streams, watchers, updater and all remaining upstream features |
| R16 | Language-specific async/sync or runspace semantics, predictable data conversion and cancellation |

## Definition of parity
Full parity = all entries of the pinned upstream registry + public official client surface + event/error/global/config inventories have disposition, wrapper or precise equivalent, documentation, tests, and source references. Native calls must go to native runtime, not silently use language libraries. Browser/DOM-only actions remain in JS with a documented companion/delegation path; platform-unsupported actions return or preserve explicit errors. Internal-only routes must be classified; never expose private/unsafe internals as supported public API without a documented reason. Unknown future methods can use raw invoke but raw invoke does not count as typed parity. No unsupported or deferred entry is silently accepted as done. SDK-provided features (RPC, stream, launch, multi-window supervision) are separate from upstream parity.

## Non-goals and decision constraints
No shared runtime or dependency between repositories; the RPC wire format may match across independent packages for consistency. No database or session persistence engine, no GUI component abstraction, no arbitrary backend eval or JS injection, no automatic unrestricted native permission policy, no reimplementation of neu resource archive without specification/tests. Existing NativeHTMLKit code may be inspected for ideas; reuse only with provenance, licensing and test evidence, never runtime dependency. Avoid abstractions with only one implementation unless needed for test doubles. Do not promise a platform feature that upstream cannot perform.
