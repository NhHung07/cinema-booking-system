from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.domain.entities.seat_hold import HoldStatus


class SeatHoldResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    hold_id: UUID
    showtime_id: int
    seat_ids: list[int]
    status: HoldStatus
    expires_at: datetime
    booking_id: int | None
