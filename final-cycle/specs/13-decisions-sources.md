# 13 — Decisions, external references and open feasibility questions

## Decisions (approved conversation scope)

- D01 one existing repo/distribution; Designer built in. D02 native Python/uv output, no visual-runtime interpreter. D03 Python only; no PowerShell abstraction. D04 no backward compatibility requirement for generated project layouts; preserve existing SDK capabilities. D05 broad refactor authorized to remove duplication; native transport/core changes need evidence. D06 one generator/project service/catalogue/renderer/knowledge base; skills-only, MCP-only and direct code workflows. D07 no external visual builder; React/Mantine/dnd-kit/CodeMirror existing stack. D08 terminal, PTY/ConPTY, HTTP SSE, NDJSON/raw and streaming UI in this cycle. D09 stock Neutralino, no mandatory server or AI; Node build-time only. D10 Linux/Windows verified target; platform claims based on new actual tests. D11 F00 strict approval gate and finite F01–F11 release cycle, no publication without permission.

## Proposed decisions requiring F00 evidence

| Question | Preferred option | Alternative / criterion |
|---|---|---|
| uv layout | retain proven flat layout initially | src layout only if all packaging modes proven simpler |
| Installed app metadata | package-local materialized config/resource with canonical root metadata | use installed distribution metadata if simpler; no checkout assumption |
| Desktop payload | reuse existing packaging with wheel-aware binary support | canonical built wheel input if it simplifies and preserves update flow |
| Renderer context | shared adapters and scoped RenderHost | isolated trusted canvas if overlays require; no second renderer |
| Reliable delivery | existing RPC credit + seq/ACK extension | minimal typed protocol change only if measured; update fixtures |
| Linux PTY | stdlib POSIX with correct safe spawn | helper if threading/controlling tty needs it |
| Windows PTY | pywinpty/ConPTY | proven equivalent if wheel/cleanup failures; no fake pipes |
| HTTP SSE | HTTPX + httpx-sse | bounded spec decoder if existing parser cannot enforce limits |
| MCP SDK | official stable version with fallback | beta extension only where negotiated/supported |
| Project files | single tracked design document to start | per-page split if scale/merge evidence; same model |
| Distribution optional deps | extras + lazy imports | base dep only if packaging/benefit justifies |
| Release version | owner decides after qualification | do not tag/publish automatically |

## Sources inspected

Local exact archive and source paths recorded in 01-baseline-audit.md; existing specs 01–24, ADRs, AGENTS.md, docs/platforms.md, maintenance/issues.json, source and manifests are authoritative for current SDK. This package proposes architecture; it is not evidence that new features already work. No implementation/prototype or new full tests executed during this preparation.

External reference links (verify exact versions/license/API at F00):

- MCP Skills extension beta: https://skills.extensions.modelcontextprotocol.io/specification/beta/skills ; official repository https://github.com/modelcontextprotocol/ext-skills ; Python SDK skills API https://py.sdk.modelcontextprotocol.io/v2/api/mcp/server/skills/ . The extension declares `io.modelcontextprotocol/skills`, requires skills/list and skills/get; actual client activation/approval remains client-controlled.
- Official MCP SDK: https://py.sdk.modelcontextprotocol.io/get-started/ ; https://py.sdk.modelcontextprotocol.io/run/ ; https://py.sdk.modelcontextprotocol.io/servers/resources/ . STDIO, tools/resources and explicit capability discovery. Pin a compatible released version, don't assume all v2 docs match installed version.
- xterm.js: https://xtermjs.org/docs/ ; https://xtermjs.org/docs/guides/flowcontrol/ ; https://xtermjs.org/docs/guides/security/ . Real terminal renderer, explicit flow control and security boundary.
- Windows PTY: https://github.com/andfoy/pywinpty ; verify real ConPTY, native DLL/ABI/wheels and lifecycle.
- HTTPX SSE: https://github.com/florimondmanca/httpx-sse ; exposes event ID/retry and does not provide automatic reconnection policy. Check parser bounds and compatibility.
- Normative SSE parsing: https://html.spec.whatwg.org/multipage/server-sent-events.html . HTTP POST SSE usage is client extension, not browser EventSource method semantics.
- uv package/build: https://docs.astral.sh/uv/concepts/projects/ ; existing spec 23 is more directly relevant to current integration.

No dependency upgrade or new numeric version pin is invented. Record installed versions and exact lockfiles in F00 evidence. Original SDK archive not redistributed in this handoff.
