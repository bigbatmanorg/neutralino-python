# F05 — functional app generation: frozen design (Linux first)

Date: 2026-12-06. Spec: `final-cycle/specs/06-functions-bindings.md`. Builds on
`development/bindings.py` (descriptor and binding validation), `development/emitter.py`
(handlers, starters), F03/F04 Designer. Python is the authority; the page edits through
ops (`set_function`, `set_binding`, `set_state`) and shows Python's diagnostics.

## Schema additions (`final-cycle/contracts/design.schema.json`, `bindings.py`)

Function descriptor gains: `origin {path, line}`, `signature_fingerprint` (sha256 of the
normalised parameter list), `source_digest`, `discovery: static|dynamic|manual`,
`override` (user-edited parameter metadata wins over rediscovery).
Parameter gains: `default_known` (false when the default is not a literal),
`intent: none|file|directory|save_file|secret`, `constraints {min, max, options,
min_length, max_length}`, `widget` (a component type that overrides the inferred one).

Binding gains (`result` stays as the one-output shorthand):
- `outputs: [{kind: component, node, property, path?} | {kind: state, key, path?} |
  {kind: notify, level?} | {kind: navigate, route}]`
- source `transform {path?, convert?: int|float|str|bool|date}` (no expressions, no eval);
  literal `null` means "unset" and is passed as `None`;
- selection sources with a `path` (fields of the selected rows);
- trigger `{lifecycle: "page_build"}` (runs once when the page is built);
- `loading {node}` (sets the node's `loading`/`disabled` while running),
  `progress {node, property}` (generator items or `(done, total)` tuples),
  `error {kind: notify|component, node?, property?}`, `cancel {node, event}`;
- type check: a source's prop kind against the parameter annotation (`TYPE_MISMATCH`, a
  warning when the annotation is unresolved).

`execution` keeps its meaning (sync|async|generator|async_generator: the callable's
kind). Sync work runs on the engine's thread pool and cannot be killed: cancel drops its
late result and sets `ctx.cancelled` only for functions that declare a `ctx` parameter
(`neutralino.ui.CallContext`, existing cancellation token in `execution.py` if present,
else a small new one). Async work: the task is cancelled. Generators: closed between
items. `latest_wins` cancels superseded async work and drops every superseded result;
`single_flight` ignores calls while one runs. A stale result is never written.

## Python modules

| Module | API |
|---|---|
| `development/discovery.py` | `discover(root, target: str) -> {functions: [descriptor], diagnostics}`: `ast.parse` only; top-level `def`/`async def`; Enum/Literal/dataclass in the same module become options/nested fields; decorated functions discovered with a warning; methods and star-imports diagnosed. `stale(doc, root) -> diagnostics` (`STALE_FUNCTION` when the fingerprint changed, `MISSING_FUNCTION`) |
| `development/_inspect_worker.py` + `discovery.inspect_dynamic(root, target, *, approved, timeout=20)` | only with literal `approved=True`; `uv run python -I -m neutralino.development._inspect_worker` (or the current interpreter, as the Designer's `interpreter` option) in an owned process group, JSON on stdout, bounded output, killed on timeout; documented: imports run the user's code, a separate process is not a sandbox |
| `development/forms.py` | `form_for(descriptor) -> [node]`: str→TextInput, int/float→NumberInput (constraints), bool→Switch, Enum/Literal/options→Select, Path+intent→FileInput / folder or save picker button, date→DateInput, datetime→DateTimePicker, list[str]→TagsInput, dataclass→nested fields, dict/unknown→JsonInput, secret→PasswordInput; required→`required`, Optional→clearable |
| `development/quickgui.py` | `infer_output(annotation, sample=None) -> node`: str/number→Text, long str→Code, list[dict]/list[dataclass]→DataTable with inferred columns, dict→JsonViewer, Path→Anchor/file text, Iterator/AsyncIterator[str]→LogViewer, `bytes`→Text with size, unknown→JsonViewer; `plan(root, file, functions) -> commands` (a page per function: form, Run button, binding with loading/error/cancel, output; navigation when several); `create(dest, file, functions)` writes a normal uv designer project referencing the user's module by path (copies the file only with `copy=True`) |

## RPC and CLI

| Name | Params | Result |
|---|---|---|
| `designer_discover` | `{target}` (a project-relative module path) | `discover(...)` |
| `designer_inspect` | `{target, approved}` | `inspect_dynamic(...)` |
| `designer_quickgui` | `{file, functions, dry_run}` | `{commands, design?}`; with `dry_run: false` applies to the open project as one edit |
| `designer_stale` | — | `{diagnostics}` |

CLI: `neutralino discover PATH [--json]`, `neutralino quickgui FILE [--function NAME ...] --out DIR [--copy]`.

## Page (designer/src)

Functions panel (discover a module, list functions with parameters, edit metadata →
`set_function`, stale/missing warnings, "inspect by running" with an approval dialog),
binding editor (trigger node+event or page build, one row per parameter with a source
picker and transform, outputs, loading/progress/error/cancel, concurrency), state panel
(`set_state`), Quick GUI wizard (file → discover → choose functions → confirm parameters
and outputs → preview → apply). Test ids: `functions-panel`, `fn-row-<id>`,
`binding-editor`, `binding-arg-<name>`, `state-panel`, `quickgui-wizard`, `btn-discover`,
`btn-inspect-confirm`.

## Tests

`tests/unit/test_discovery.py` (fixtures with import side effects that must not happen;
positional-only, keyword-only, `*args`, `**kw`, non-literal defaults, async generators,
Literal/Enum/dataclass, syntax error), dynamic inspection with timeout and kill;
`test_emitter.py` generated handlers built and run with the SDK: outputs, transforms,
null, selection path, page_build, loading reset after an exception, cancel mid-stream,
superseded sync result never written, latest_wins cancels async work;
`tests/unit/test_quickgui.py`: a file-processor fixture end to end (generate, build pages
with the SDK, call the binding, see the DataTable/LogViewer output). Native: the
generated file processor run in a real window (form filled with real input, result
visible, cancel), and the Designer panels.
