"""Deterministic user-owned example; no filesystem or network side effects."""


def make_report(query: str, *, include_details: bool = False) -> str:
    label = query or "all records"
    return f"Report: {label}" + (" (details included)" if include_details else "")
