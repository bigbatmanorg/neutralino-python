"""HTTP streaming: server-sent events, NDJSON, text and raw bytes.

The decoders (``SSEDecoder``, ``NDJSONDecoder``, ``TextDecoder``,
``BytesChunker``) need only the standard library. The clients (``SSEClient``,
``SyncSSEClient``) need httpx2: ``pip install "neutralino-python[streaming]"``;
it is imported when a client is created. ``relay_events`` hands a stream to
the page through ``@app.expose(stream=True)``. See ``docs/streaming.md``.
"""

from __future__ import annotations

from ._client import ReconnectPolicy, SSEClient, StreamLimits
from ._decoders import BytesChunker, NDJSONDecoder, SSEDecoder, SSEEvent, TextDecoder
from ._errors import (
    ReconnectExhausted,
    StreamCancelledError,
    StreamContentTypeError,
    StreamError,
    StreamFrameTooLarge,
    StreamProtocolError,
    StreamStatusError,
    StreamTimeoutError,
    StreamTransportError,
)
from ._relay import relay_events
from ._sync import SyncSSEClient, SyncStream

__all__ = [
    "BytesChunker",
    "NDJSONDecoder",
    "ReconnectExhausted",
    "ReconnectPolicy",
    "SSEClient",
    "SSEDecoder",
    "SSEEvent",
    "StreamCancelledError",
    "StreamContentTypeError",
    "StreamError",
    "StreamFrameTooLarge",
    "StreamLimits",
    "StreamProtocolError",
    "StreamStatusError",
    "StreamTimeoutError",
    "StreamTransportError",
    "SyncSSEClient",
    "SyncStream",
    "TextDecoder",
    "relay_events",
]
