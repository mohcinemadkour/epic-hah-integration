"""Exponential backoff for transient downstream failures (FHIR 5xx, network).

In production this is backed by a durable queue (Azure Service Bus) with the
broker handling redelivery; here we expose the policy as a reusable async
helper plus the attempt-counting that drives the DLQ hand-off.
"""
from __future__ import annotations

import asyncio
from typing import Awaitable, Callable, TypeVar

import httpx

T = TypeVar("T")

# Transient: worth retrying. Permanent (4xx except 429): do not retry, DLQ now.
_TRANSIENT_STATUS = {429, 500, 502, 503, 504}


def is_transient(exc: Exception) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in _TRANSIENT_STATUS
    return isinstance(exc, (httpx.ConnectError, httpx.ReadTimeout,
                            httpx.ConnectTimeout))


async def with_retry(fn: Callable[[], Awaitable[T]], *, max_retries: int,
                     base_delay: float) -> T:
    attempt = 0
    while True:
        try:
            return await fn()
        except Exception as exc:  # noqa: BLE001
            attempt += 1
            if attempt > max_retries or not is_transient(exc):
                raise
            await asyncio.sleep(base_delay * (2 ** (attempt - 1)))
