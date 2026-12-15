"""Server-Sent Events (SSE) live stream endpoint filtered by user device permissions."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import StreamingResponse

from app.api.deps import (
    CurrentUser,
    get_app_settings,
    get_current_user,
    get_live_broker,
)
from app.core.config import Settings
from app.core.errors import ApiError
from app.core.live import LiveEventBroker
from app.schemas.telemetry import DEVICE_ID_PATTERN

router = APIRouter(tags=["stream"])


@router.get(
    "/stream",
    summary="Server-Sent Events stream of live telemetry and new events",
    responses={
        200: {
            "content": {"text/event-stream": {}},
            "description": "Live SSE stream filtered by the user's permitted devices.",
        }
    },
)
async def stream_live_updates(
    request: Request,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    broker: Annotated[LiveEventBroker, Depends(get_live_broker)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    device_id: Annotated[str | None, Query(pattern=DEVICE_ID_PATTERN)] = None,
) -> StreamingResponse:
    """Push live telemetry and event updates filtered by permitted devices."""
    if device_id is not None and not current_user.can_access_device(device_id):
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "device_access_denied",
            f"Access to device '{device_id}' is not permitted",
        )

    loop = asyncio.get_running_loop()
    subscription = broker.subscribe(
        loop=loop,
        all_devices=current_user.all_devices_access,
        permitted_devices=current_user.permitted_device_ids,
        device_filter=device_id,
    )

    async def _event_generator() -> AsyncIterator[str]:
        try:
            connected_payload = json.dumps(
                {
                    "status": "connected",
                    "advisory_only": True,
                    "device_filter": device_id,
                }
            )
            yield f"event: connected\ndata: {connected_payload}\n\n"

            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(
                        subscription.queue.get(),
                        timeout=settings.sse_heartbeat_seconds,
                    )
                except TimeoutError:
                    yield ": keepalive\n\n"
                    continue

                data_json = json.dumps(msg.payload)
                yield f"event: {msg.event_type}\ndata: {data_json}\n\n"
        except asyncio.CancelledError:
            raise
        finally:
            broker.unsubscribe(subscription)

    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )

