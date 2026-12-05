from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class SavedBookingResponse:
    fingerprint: str
    body: dict


class BookingIdempotencyRepository(Protocol):
    def claim_or_read(self, user_id: int, key: str, fingerprint: str) -> SavedBookingResponse | None:
        """Trả về None khi giao dịch này sở hữu khóa vừa được tạo."""
        ...

    def complete(self, user_id: int, key: str, booking_id: int, response_body: dict) -> None: ...
