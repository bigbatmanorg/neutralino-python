"""Relay a stream to the page over the existing RPC stream (``expose(stream=True)``).

The RPC layer already has credit-based flow control and cancellation: the
page's credit decides how fast this generator is pulled, and a cancel from the
page closes it (which closes the HTTP response). This module only batches items
so that small events do not each cost an RPC message.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from typing import Any

from ..errors import ValidationError
from ..protocol import dumps
from ..rpc import RpcLimits
from ._decoders import SSEEvent
from ._errors import StreamFrameTooLarge

_DONE = object()


class _Failed:
    def __init__(self, exc: BaseException) -> None:
        self.exc = exc


def _event_dict(item: Any) -> Any:
    if isinstance(item, SSEEvent):
        return {"event": item.event, "data": item.data, "id": item.id}
    return item


async def relay_events(
    events: AsyncIterator[Any],
    *,
    batch: int = 64,
    max_wait: float = 0.05,
    max_batch_bytes: int | None = None,
    convert: Callable[[Any], Any] = _event_dict,
) -> AsyncIterator[list[Any]]:
    """Yield lists of items for an ``@app.expose(stream=True)`` handler.

    A list is sent when it holds ``batch`` items, when ``max_wait`` seconds
    passed since its first item, or when the next item would take it over
    ``max_batch_bytes`` (default: the RPC chunk limit less 1 KiB). Items are
    never split: one item over that size raises ``StreamFrameTooLarge``.
    ``SSEEvent`` becomes ``{"event", "data", "id"}``; other items must be JSON.
    At most ``batch`` items are read ahead of what the page has accepted.

    Example::

        @app.expose(stream=True, timeout=120)
        async def chat(prompt: str):
            async with SSEClient() as client, client.connect(
                method="POST", url=URL, json={"prompt": prompt}
            ) as events:
                async for chunk in relay_events(events):
                    yield chunk
    """
    if isinstance(batch, bool) or not isinstance(batch, int) or batch < 1:  # pyright: ignore[reportUnnecessaryIsInstance]
        raise ValidationError(f"batch must be a positive int, got {batch!r}")
    if not max_wait >= 0:
        raise ValidationError(f"max_wait must be >= 0 seconds, got {max_wait!r}")
    limit = max_batch_bytes or RpcLimits().max_chunk_bytes - 1024
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=batch)

    async def pump() -> None:
        try:
            async for item in events:
                await queue.put(item)
        except asyncio.CancelledError:
            raise
        except BaseException as exc:
            await queue.put(_Failed(exc))
            return
        await queue.put(_DONE)

    task = asyncio.create_task(pump())
    carry: list[tuple[Any, int]] = []
    try:
        while True:
            if carry:
                first = carry.pop()
            else:
                got = await queue.get()
                if got is _DONE:
                    return
                if isinstance(got, _Failed):
                    raise got.exc
                first = _sized(convert(got), limit)
            buf, size = [first[0]], first[1] + 2
            until = loop.time() + max_wait
            done = False
            while len(buf) < batch:
                left = until - loop.time()
                try:
                    got = (
                        await asyncio.wait_for(queue.get(), left)
                        if left > 0
                        else queue.get_nowait()
                    )
                except (TimeoutError, asyncio.QueueEmpty):
                    break
                if got is _DONE:
                    done = True
                    break
                if isinstance(got, _Failed):
                    yield buf
                    raise got.exc
                item, n = _sized(convert(got), limit)
                if size + n + 1 > limit:
                    carry.append((item, n))
                    break
                buf.append(item)
                size += n + 1
            yield buf
            if done:
                return
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def _sized(item: Any, limit: int) -> tuple[Any, int]:
    n = len(dumps(item).encode())
    if n + 2 > limit:
        raise StreamFrameTooLarge("relayed item (RPC chunk limit)", limit, n)
    return item, n
