"""Bell notifications (persisted; see openrole.notifications)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel

router = APIRouter(prefix="/notifications", tags=["notifications"])


@router.get("")
def get_notifications(limit: int = Query(30, ge=1, le=100)) -> dict[str, Any]:
    from openrole.notifications import list_notifications

    return list_notifications(limit=limit)


class ReadBody(BaseModel):
    upto_id: int | None = None


@router.post("/read")
def read_notifications(body: ReadBody) -> dict[str, Any]:
    from openrole.notifications import mark_read

    return {"marked": mark_read(body.upto_id)}
