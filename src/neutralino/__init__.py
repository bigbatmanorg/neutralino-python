"""neutralino-python: typed Python SDK for the Neutralinojs runtime.

Backend-owned apps::

    from neutralino import Application
    app = Application(resources="./frontend/dist", title="Hello")

    @app.expose()
    def greet(name: str) -> str:
        return f"Hello {name}"

    app.run()

Extensions launched by the runtime use :class:`Extension`; raw access to a
running runtime uses :class:`AsyncClient` / :class:`Client`.
"""

from __future__ import annotations

from .application import (
    Application,
    AppMetadata,
    AppState,
    AsyncApplication,
    Frontend,
    app_metadata,
)
from .client import AsyncClient
from .errors import (
    CallCancelledError,
    CallTimeoutError,
    ConnectionLostError,
    CredentialsError,
    NativeError,
    NeutralinoError,
    NotReadyError,
    ProtocolError,
    QueueFullError,
    RpcError,
    RuntimeIntegrityError,
    StartupError,
    UnsupportedError,
    ValidationError,
)
from .events import Event, EventBus, EventStream, Subscription
from .extension import AsyncExtension, Extension
from .rpc import RPC_EVENT, MethodInfo, RpcContext, RpcLimits
from .runtime import CLIENT_VERSION, CORE_VERSION
from .sync_client import Client
from .types import UNSET, Credentials, JSONValue, Limits, Unset
from .windows import ManagedWindow

__version__ = "0.2.0"

__all__ = [
    "CLIENT_VERSION",
    "CORE_VERSION",
    "RPC_EVENT",
    "UNSET",
    "AppMetadata",
    "AppState",
    "Application",
    "AsyncApplication",
    "AsyncClient",
    "AsyncExtension",
    "CallCancelledError",
    "CallTimeoutError",
    "Client",
    "ConnectionLostError",
    "Credentials",
    "CredentialsError",
    "Event",
    "EventBus",
    "EventStream",
    "Extension",
    "Frontend",
    "JSONValue",
    "Limits",
    "ManagedWindow",
    "MethodInfo",
    "NativeError",
    "NeutralinoError",
    "NotReadyError",
    "ProtocolError",
    "QueueFullError",
    "RpcContext",
    "RpcError",
    "RpcLimits",
    "RuntimeIntegrityError",
    "StartupError",
    "Subscription",
    "Unset",
    "UnsupportedError",
    "ValidationError",
    "__version__",
    "app_metadata",
]
