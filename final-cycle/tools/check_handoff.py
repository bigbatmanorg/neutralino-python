#!/usr/bin/env python3
"""Check specification links, phase dependencies, unique IDs and draft fixture syntax.
Optional: install jsonschema to validate draft JSON Schema fixtures as well.
This verifies the handoff, not the SDK implementation.
"""

import ast
import json
from pathlib import Path

root = Path(__file__).resolve().parents[1]


def load(name):
    return json.loads((root / name).read_text(encoding="utf-8"))


phases = load("tasks.json")["phases"]
acceptance = load("acceptance.json")["criteria"]
aids = {a["id"] for a in acceptance}
assert len(aids) == len(acceptance), "duplicate acceptance ID"
seen_phases, seen_tasks, referenced = set(), set(), set()
for p in phases:
    assert p["id"] not in seen_phases
    assert set(p["depends_on"]) <= seen_phases, p["id"]
    seen_phases.add(p["id"])
    for t in p["tasks"]:
        assert t["id"] not in seen_tasks
        seen_tasks.add(t["id"])
        assert (root / t["spec"]).is_file(), t["spec"]
        assert t["status"] == "pending"
        assert set(t["acceptance_ids"]) <= aids
        referenced.update(t["acceptance_ids"])
assert referenced == aids
assert all(a["task"] in seen_tasks and a["status"] == "pending" for a in acceptance)
assert phases[0]["owner_approval_required"]
for p in root.rglob("*.json"):
    json.loads(p.read_text(encoding="utf-8"))
ast.parse((root / "fixtures/example-user-function.py").read_text(encoding="utf-8"))
try:
    import jsonschema
except ImportError:
    print("Optional JSON Schema validation skipped: jsonschema not installed")
else:
    for schema, fixture in [("design", "design"), ("commands", "command")]:
        s = load(f"../contracts/{schema}.schema.json")  # moved to the repo's contracts/ (F11)
        jsonschema.Draft202012Validator.check_schema(s)
        jsonschema.Draft202012Validator(s).validate(load(f"fixtures/example-{fixture}.json"))
    print("Draft schemas and fixtures: valid")
print(
    f"OK: {len(phases)} phases, {len(seen_tasks)} tasks, {len(aids)} acceptance criteria."
    " No implementation results claimed."
)
