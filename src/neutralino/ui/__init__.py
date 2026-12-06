"""Python-defined desktop UI for neutralino-python.

Build a typed component tree in Python; the bundled React/Mantine renderer
draws it in the Neutralino window and sends events back over the existing
RPC bridge. No Node.js is needed to develop or run a pure Python UI app::

    from neutralino import ui

    app = ui.Application(title="Inventory")
    with app.page("/"):
        with ui.Stack(gap="md"):
            name = ui.TextInput(label="Name", value="")
            status = ui.Text("Ready")
            ui.Button("Save", on_click=lambda: setattr(status, "text", f"Saved {name.value}"))
    app.run()
"""

from __future__ import annotations

from . import blocks, schema, validators
from ._app import Application, AsyncApplication, PageHandle, Window, current_window
from ._bases import (
    ChartComponent,
    CustomComponentError,
    FormComponent,
    OverlayComponent,
    TableComponent,
    TablePage,
    TableQuery,
    ValueComponent,
    ValueContainer,
)
from ._behaviours import (
    Environment,
    Limited,
    ModalHandle,
    NavigationProgress,
    NotificationHandle,
    Pending,
    Viewport,
    debounce,
    normalize_binding,
    throttle,
)
from ._calls import CallContext, CallGroup
from ._component import Component, Subscription, detached
from ._dates import LOCALES
from ._desktop import AppPaths, DesktopHelpers, Settings, SettingsChange, desktop_routes
from ._events import (
    ChangeEvent,
    EnvironmentEvent,
    Event,
    IdleEvent,
    RowActionEvent,
    ScheduleEventChange,
    ScheduleRangeEvent,
    ScheduleSlotEvent,
    SubmitEvent,
    TableEvent,
)
from ._filters import DateRange, Filter, FilterEvent, FilterPanel
from ._protocol import PROTOCOL_VERSION, UiLimits
from ._schedule import Recurrence, RecurrenceRule, ScheduleEvent, expand_events, parse_rrule
from ._security import NativeProfile, profile_routes
from ._session import Page
from ._state import State
from ._tables import Column, RowAction
from ._theme import theme
from .components import *  # noqa: F403
from .components import __all__ as _components_all
from .validators import FieldError

__all__ = [  # pyright: ignore[reportUnsupportedDunderAll]
    "PROTOCOL_VERSION",
    "AppPaths",
    "Application",
    "AsyncApplication",
    "CallContext",
    "CallGroup",
    "ChangeEvent",
    "ChartComponent",
    "Column",
    "CustomComponentError",
    "DateRange",
    "Component",
    "DesktopHelpers",
    "Environment",
    "EnvironmentEvent",
    "Event",
    "FieldError",
    "Filter",
    "FilterEvent",
    "FilterPanel",
    "FormComponent",
    "IdleEvent",
    "LOCALES",
    "Limited",
    "ModalHandle",
    "NavigationProgress",
    "NotificationHandle",
    "OverlayComponent",
    "Page",
    "PageHandle",
    "Pending",
    "Recurrence",
    "RecurrenceRule",
    "RowAction",
    "RowActionEvent",
    "ScheduleEvent",
    "ScheduleEventChange",
    "ScheduleRangeEvent",
    "ScheduleSlotEvent",
    "Settings",
    "SettingsChange",
    "State",
    "SubmitEvent",
    "Subscription",
    "TableComponent",
    "TableEvent",
    "TablePage",
    "TableQuery",
    "UiLimits",
    "NativeProfile",
    "ValueComponent",
    "ValueContainer",
    "Viewport",
    "Window",
    "current_window",
    "debounce",
    "desktop_routes",
    "profile_routes",
    "detached",
    "expand_events",
    "normalize_binding",
    "parse_rrule",
    "theme",
    "blocks",
    "schema",
    "throttle",
    "validators",
    *_components_all,
]
