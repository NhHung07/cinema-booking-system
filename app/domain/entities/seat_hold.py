from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

HoldStatus = Literal["ACTIVE", "EXPIRED", "RELEASED", "CONFIRMED"]


@dataclass(frozen=True)
class SeatHold:
    hold_id: UUID
    user_id: int
    showtime_id: int
    seat_ids: list[int]
    expires_at: datetime
    status: HoldStatus = "ACTIVE"
    booking_id: int | None = None
