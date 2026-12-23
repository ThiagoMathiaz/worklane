import asyncio
import json

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from sqlalchemy import text

from ..db import SessionLocal
from ..templates_helpers import render

router = APIRouter()

SUBSCRIBERS: dict[int, list[asyncio.Queue]] = {}


@router.get("/events", response_class=HTMLResponse)
def events_page(request: Request):
    return render(request, "events.html")


@router.get("/events/stream")
async def event_stream(request: Request, org_id: str = "0", event_type: str = ""):
    oid = int(org_id) if org_id.isdigit() else 0

    async def stream():
        queue: asyncio.Queue = asyncio.Queue(maxsize=50)
        SUBSCRIBERS.setdefault(oid, []).append(queue)
        try:
            yield f"event: hello\ndata: {{\"org\": {oid}}}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=15)
                    yield f"data: {msg}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            subs = SUBSCRIBERS.get(oid, [])
            if queue in subs:
                subs.remove(queue)

    return StreamingResponse(stream(), media_type="text/event-stream")


def publish(org_id: int, event: str, payload: dict):
    """Called by request handlers after commits."""
    message = json.dumps({"event": event, "data": payload})
    for queue in SUBSCRIBERS.get(org_id, []):
        try:
            queue.put_nowait(message)
        except asyncio.QueueFull:
            pass