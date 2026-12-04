"""Server-driven form: a form generated from a validated schema.

The schema is plain data (as a server or a settings file would send it):
field types, required/min/max/pattern rules, options, a repeated list of
order lines, a nested group and a ``visible_when`` condition. Nothing in it is
executed: ``ui.Form.from_schema`` maps it to typed components and
``ui.validators`` rules, and the submit goes to a *registered* action. Python
validates again on submit (types, rules, the server check below) before the
action runs.

Run: ``uv run python examples/patterns/dynamic_form.py``
"""

from __future__ import annotations

from typing import Any

from neutralino import ui

SCHEMA: dict[str, Any] = {
    "fields": [
        {"name": "name", "type": "text", "label": "Name", "required": True, "min_length": 2},
        {"name": "email", "type": "email", "label": "E-mail", "required": True},
        {
            "name": "kind",
            "type": "segmented",
            "options": ["person", "company"],
            "default": "person",
        },
        {
            "name": "company",
            "type": "group",
            "label": "Company",
            "visible_when": {"field": "kind", "equals": "company"},
            "fields": [
                {"name": "title", "type": "text", "label": "Company name", "required": True},
                {
                    "name": "vat",
                    "type": "text",
                    "label": "VAT number",
                    "required": True,
                    "pattern": "[A-Z]{2}[0-9]{6,10}",
                    "pattern_message": "Two letters and 6-10 digits",
                },
            ],
        },
        {
            "name": "lines",
            "type": "list",
            "label": "Order lines",
            "add_label": "Add line",
            "min_items": 1,
            "max_items": 5,
            "default": [{"sku": "A-100", "qty": 1}],
            "fields": [
                {
                    "name": "sku",
                    "type": "select",
                    "label": "Item",
                    "options": ["A-100", "B-200", "C-300"],
                    "default": "A-100",
                    "required": True,
                },
                {
                    "name": "qty",
                    "type": "integer",
                    "label": "Qty",
                    "min": 1,
                    "max": 99,
                    "default": 1,
                },
            ],
        },
        {"name": "delivery", "type": "date", "label": "Delivery date", "placeholder": "YYYY-MM-DD"},
        {"name": "newsletter", "type": "checkbox", "label": "Send me news"},
    ],
    "submit_label": "Place order",
    "reset_label": "Reset",
    "submit_action": "place_order",
}

BLOCKED_DOMAINS = {"example.invalid"}


def server_check(values: dict[str, Any]) -> dict[str, str] | None:
    """Authoritative server-side validation (after the field rules)."""
    errors: dict[str, str] = {}
    if str(values.get("email", "")).rsplit("@", 1)[-1] in BLOCKED_DOMAINS:
        errors["email"] = "This e-mail domain is not accepted"
    if sum(int(line["qty"]) for line in values.get("lines", [])) > 100:
        errors["lines"] = "At most 100 items per order"
    return errors or None


def build(orders: list[dict[str, Any]] | None = None) -> tuple[ui.Form, ui.schema.Actions]:
    """Build the form in the current container; submitted orders go to ``orders``."""
    store = orders if orders is not None else []
    actions = ui.schema.Actions()

    @actions.action("place_order")
    def place_order(ev: ui.schema.ActionEvent) -> None:  # pyright: ignore[reportUnusedFunction]
        store.append(ev.values)
        window = ui.current_window()
        if window is not None:
            window.notify("Order placed", color="green")

    form = ui.Form.from_schema(SCHEMA, actions=actions, validate=server_check)
    return form, actions


def main() -> None:
    app = ui.Application(title="Dynamic form", width=720, height=820)
    with app.page("/"), ui.Container(size="sm"):
        ui.Title("New order", order=2)
        build()
    app.run()


if __name__ == "__main__":
    main()
