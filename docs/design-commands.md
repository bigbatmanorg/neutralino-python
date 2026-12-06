# Design commands: the language of `apply_commands`

A Designer project (`design/project.json`) changes only through command batches: the
Designer's edits, `apply_commands` over MCP and the RPC all send the same envelope. The
frozen JSON Schemas are served byte for byte with these docs:

- `contracts/commands.schema.json`: the envelope and every op
  (MCP resource `neutralino://docs/contracts/commands.schema.json`);
- `contracts/design.schema.json`: the document, including node, function, binding, source
  and output shapes (`neutralino://docs/contracts/design.schema.json`).

`neutralino docs export DIR` writes both under `DIR/contracts/`.

Over MCP you send only `commands`; the server fills in `project_id` and `transaction_id`
(pass your own `transaction_id` to make a retry commit once). Pass `dry_run: true` to
validate a batch and see the files it would change and the resulting design without
committing anything: the revision stays where it was.

## Ops

| Op | Fields (required in bold) |
|---|---|
| `insert_node` | **page, parent, slot, index, node** (`{id, type, props, children?}`) |
| `paste_nodes` | **page, parent, slot, index, nodes** (ids are renamed when taken) |
| `move_node` | **page, node, parent, slot, index** |
| `update_props` / `unset_props` | **page, node, props** / **page, node, properties** |
| `set_alias` | **page, node**, alias (null clears) |
| `remove_node` / `duplicate_node` | **page, node**, remove_references |
| `add_page` / `update_page` / `remove_page` | **page** (object for add; id otherwise), window, title, route, remove_references |
| `set_binding` / `remove_binding` | **binding** / **id** |
| `set_function` / `remove_function` | **function** / **id**, remove_references |
| `set_theme` | **theme** (`color_scheme`, `primary_color`, `font_family`, `radius`, ...) |
| `set_state` | **name**, value, remove |
| `set_window` / `remove_window` | **window** (`{id, title, pages}`) / **id** |
| `set_asset` / `remove_asset` | **asset** (`{id, path, kind}`) / **id** |

The slot of a container's children is `children`. A node's `type` is a component name
(`list_components`, `describe_component` give its props and events). Ids match
`^[A-Za-z][A-Za-z0-9_-]{0,63}$`.

## Bindings

A binding calls one function when its trigger fires and routes the result:

- `trigger`: `{node, event}` (an event of the node's component, e.g. `click`) or
  `{lifecycle: "page_build"}` (once, when the page is built);
- `arguments`: one source per parameter: `{kind: "literal", value}`,
  `{kind: "component", node, property}`, `{kind: "state", name}`,
  `{kind: "event", path}`, `{kind: "selection", node, path}`, `{kind: "fields", fields}`;
  a source may carry `transform: {path?, convert?}`; a parameter named `ctx` is never bound;
- `result` (one component output, `{node, property}`) or `outputs`: a list of
  `{kind: "component", node, property}`, `{kind: "state", key}`,
  `{kind: "notify", level?}`, `{kind: "navigate", route}`;
- optional `loading {node}`, `progress {node, property}`, `error {kind: "notify"}` or
  `{kind: "component", node, property}`, `cancel {node, event}`, and `concurrency`
  (`single_flight`, `latest_wins`, `parallel`).

The function is a descriptor from `discover_functions` (pass the one it returns; it
carries `origin`, `source_digest` and `signature_fingerprint`, so `validate_project`
warns with `STALE_FUNCTION` when the code changes later).

## Worked example

A fresh project from `create_project(project="board", name="Board", template="designer")`
has page `main` with a `Stack` root `root`. Write `board/functions/greet.py` with
`write_project_source`:

```python
def greet(name: str) -> str:
    return f"Hello, {name}"
```

Then one batch (at the revision `get_design` returned) adds an input, a button and a text,
the function and a click binding. The `function` object below is the minimum a
descriptor needs; in practice pass what `discover_functions(project="board",
target="board/functions/greet.py")` returned:

```json
[
  {"op": "insert_node", "page": "main", "parent": "root", "slot": "children", "index": 0,
   "node": {"id": "name", "type": "TextInput", "props": {"label": "Name", "value": ""}}},
  {"op": "insert_node", "page": "main", "parent": "root", "slot": "children", "index": 1,
   "node": {"id": "hello", "type": "Button", "props": {"label": "Greet"}}},
  {"op": "insert_node", "page": "main", "parent": "root", "slot": "children", "index": 2,
   "node": {"id": "answer", "type": "Text", "props": {"text": ""}}},
  {"op": "set_function", "function": {
    "id": "greet", "module": "board.functions.greet", "callable": "greet",
    "execution": "sync", "returns": "str",
    "parameters": [{"name": "name", "kind": "positional_or_keyword", "type": "str",
                    "required": true}]}},
  {"op": "set_binding", "binding": {
    "id": "say_hello", "page": "main", "trigger": {"node": "hello", "event": "click"},
    "function": "greet",
    "arguments": {"name": {"kind": "component", "node": "name", "property": "value"}},
    "result": {"node": "answer", "property": "text"},
    "loading": {"node": "hello"}, "concurrency": "single_flight"}}
]
```

A refused batch changes nothing and names each problem in
`error.details.diagnostics` (`path` points into the batch, e.g. `$.commands[4].binding`).
After a commit, `validate_project` and `test_application` check the result.
