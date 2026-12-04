# Architecture and ownership

```mermaid
flowchart TD
  UI[HTML or compiled frontend] --> JS[Official Neutralino JS client]
  UI --> BR[Small SDK RPC companion]
  BR --> JS
  JS <-->|native calls and events| N[Unmodified Neutralino runtime]
  N <-->|authenticated extension WebSocket| T[SDK transport]
  T --> C[Native client and codecs]
  T --> E[Event dispatcher]
  E --> R[RPC dispatcher]
  R --> X[Language execution engine]
  L[Application supervisor] --> N
  L --> T
```

## Layers
1. Protocol/codec: JSON and message classification, error normalization, strict sizes, verified native wire mappings. No process/UI logic.
2. Transport: single socket reader; serialized sends; request correlation; lifecycle state; no user callbacks in reader. Interface permits test fake only.
3. Native client: direct method call, typed namespace/cmdlet wrappers, options, response/binary conversions. One session = one runtime connection. Native namespace helpers do not own global state.
4. Events: per-session subscriptions and event queue, ordered dispatch per subscription, exception isolation. Distinguish local dispatch from native broadcast and frontend CustomEvent detail.
5. RPC: explicit registry, peer negotiation, correlation, streaming/progress and cancel. Uses upstream app/extension events, not a second transport server.
6. Execution: Python tasks/executor or PowerShell runspaces; independent of transport. No callback on socket thread. Native calls from inside RPC cannot deadlock receive loop.
7. Application supervisor: locate runtime, validate config, provision private instance directory, launch/attach, startup timeout, child process cleanup and optional dev restart. Window manager is an ownership-aware collection of sessions. A host-owned extension uses the inherited credentials and never attempts to take over parent process ownership.
8. Runtime/dev tools: pinned assets, packaging, diagnostics and scaffold, separate from runtime call path. Static frontend companion included as resource; no Node dependency at runtime.

## State machines
Session: NEW -> CONNECTING -> CONNECTED -> READY -> CLOSING -> CLOSED; CONNECTING/CONNECTED/READY may transition to FAILED, which requires explicit cleanup. READY = native connection established and verified with supported harmless call; RPC_READY is a separate peer state. Native calls before READY fail clearly or wait only within configured bounded startup deadline. Application: CREATED -> STARTING -> RUNNING -> STOPPING -> STOPPED; failure records exit cause, cleans owned resources. Close/dispose idempotent and safe after partial startup. Never mark ready merely because a process exists. No silent auto reconnect/retry of mutating native operations. Explicit reconnect creates fresh connection generation, fails outstanding calls, resets queues and re-negotiates peers; extension process defaults to exit on disconnect. If optional reconnection cannot be proven safe, fail closed with documented explicit restart.

## Launch modes
A: configure enableExtensions and unique extension id with command or OS-specific commands (exact schema verified at Phase 0); runtime spawns backend and supplies bootstrap JSON through stdin. Read bounded input to EOF as documented, with startup deadline; validate schema; no interactive stdin assumption. Parent runtime owns itself; SDK disposes on IPC close; no implicit host kill. Explicit application exit API remains available.
B: language program spawns runtime with enableServer/enableNativeAPI/enableExtensions and exportAuthInfo as required; configure id usable for external connection, proving exact extension registration behavior first (must not spawn duplicate backend). Use port 0 where supported. Config filename is `neutralino.config.json`. Use official config and flags; preserve user settings/unknown fields, no new config replacement. Auth file location depends on resolved NL_PATH, not guessed working directory. Start in private unique instance root, use validated resource dir/package layout, and test actual NL_PATH semantics with native runtime. Never blindly delete existing user .tmp files. If auth export cannot be isolated with chosen runtime layout, fail safely and design verified alternate supported setup. Never use a fixed sleep as readiness. Supervise stdout/stderr with bounded logs and process-exit signals, poll file with monotonic deadline; parse only complete valid JSON; ensure freshness/ownership. On connect, clean auth artifact only if verified safe for frontend startup and extension children; otherwise restrict permissions and clean on exit. Only terminate child processes owned by this application. Graceful native exit -> bounded wait -> terminate -> kill fallback, using child handle not reused PID. Handle Ctrl-C and abnormal disconnect. Test launch path with spaces, Unicode and parallel instances. No global chdir; use explicit cwd, argv, env.

## Native window model
Neutralino window.create launches a separate process with independent runtime context. Expose upstream window.create faithfully as native/client convenience as discovered. SDK-managed windows are additional owned runtime sessions launched by supervisor; each has separate config/credentials/root and unique window id. Do not issue child window operations using parent socket. Route events using session/window id. Child runtime's frontend companion talks to the correct per-window extension connection. A single backend can own multiple session objects and register shared handlers per session; no third broker. Parent exit closes owned windows only; closing secondary must not close others. Adopt arbitrary windows only if authenticated explicit attachment is supported; otherwise clearly unsupported. Isolated storage may differ from upstream shared storage semantics; document and offer explicit application-level sharing, no hidden cross-process store. Validate actual mode/platform constraints. Do not fake browser mode window calls.
