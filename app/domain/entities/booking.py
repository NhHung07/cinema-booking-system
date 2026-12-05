from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum


class BookingStatus(StrEnum):
    CONFIRMED = "CONFIRMED"
    CANCELLED = "CANCELLED"


@dataclass(slots=True)
class Booking:
    id: int | None
    user_id: int
    showtime_id: int
    status: BookingStatus = BookingStatus.CONFIRMED
    created_at: datetime | None = None
    seat_ids: list[int] = field(default_factory=list)
    seat_labels_snapshot: list[str] | None = None
    seats_count_snapshot: int | None = None
    total_amount_snapshot: int | None = None


@dataclass(slots=True)
class BookingDetails:
    id: int
    user_id: int
    showtime_id: int
    status: BookingStatus
    created_at: datetime | None
    seat_ids: list[int] = field(default_factory=list)
    movie_id: int | None = None
    movie_title: str = "Không rõ"
    poster_url: str | None = None
    room_name: str = "N/A"
    start_time: datetime | None = None
    seat_labels: list[str] = field(default_factory=list)
    total_amount: int = 0


@dataclass(slots=True)
class BookingSeat:
    id: int | None
    booking_id: int
    showtime_id: int
    seat_id: int
