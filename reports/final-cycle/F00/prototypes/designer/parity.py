"""Compare the stock runtime capture with a design canvas capture (F00-02)."""

from __future__ import annotations

from typing import Any


def compare(
    runtime: dict[str, Any], design: dict[str, Any], phase: str = "initial"
) -> dict[str, Any]:
    rt = runtime["semantics"]
    ds = design[phase]["semanticsA"]
    missing = sorted(set(rt) - set(ds))
    extra = sorted(set(ds) - set(rt))
    diffs = []
    for nid in sorted(set(rt) & set(ds)):
        a, b = rt[nid], ds[nid]
        bad = [k for k in ("type", "tag", "role", "text", "shown", "inPortal") if a[k] != b[k]]
        for k in ("w", "h"):
            if abs(a[k] - b[k]) > max(2, 0.02 * a[k]):
                bad.append(k)
        if bad:
            diffs.append({"id": nid, "fields": bad, "runtime": a, "design": b})
    return {
        "runtime_nodes": len(rt),
        "design_nodes": len(ds),
        "missing": missing,
        "extra": extra,
        "diffs": diffs,
    }
