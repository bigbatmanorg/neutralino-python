# ADR-001 Baseline decisions

Status: accepted (2026-12-03)

## Context
`decisions/README.md` lists the baseline decisions the specification takes as given.

## Decision
1. Independent SDK: no runtime or build dependency on another SDK or NativeHTMLKit.
2. Direct IPC: the Python process talks to the runtime over its authenticated extension WebSocket.
3. Stock runtime: the official v6.11.0 binaries, unmodified, pinned by SHA-256 (`contracts/upstream-lock.json`).
4. No Node at runtime. Node/npm are build-time tools only (React example, JS companion tests, optional `neu`).
5. Explicit RPC registration; no eval, no generic native proxy for the frontend.
6. Native windows are separate runtime processes; the SDK never pretends to hold in-process window handles.
7. Version pin: the SDK supports exactly the locked core/client versions until the inventory is re-derived.
8. No fabricated parity: every inventory entry carries a status backed by a test id or a manual checklist entry.

## Consequences
Every later ADR is a refinement of one of these points with upstream evidence.
