from datetime import UTC, datetime, timedelta

import pytest

from app.application.services.booking_service import BookingService
from app.core.exceptions import (
    IdempotencyKeyConflictError,
    InvalidBookingError,
    SeatAlreadyBookedError,
    SeatDoesNotBelongToRoomError,
    ShowtimeNotFoundError,
    UnauthorizedBookingAccessError,
)
from app.domain.entities import Booking, BookingStatus, Seat, Showtime
from app.domain.repositories.booking_idempotency_repository import SavedBookingResponse


class FakeShowtimes:
    def __init__(self, showtime: Showtime | None) -> None:
        self.showtime = showtime

    def get_by_id(self, showtime_id: int) -> Showtime | None:
        return self.showtime if self.showtime and self.showtime.id == showtime_id else None

    def lock_by_id(self, showtime_id: int, *, shared: bool = False) -> Showtime | None:
        return self.get_by_id(showtime_id)


class FakeSeats:
    def __init__(self, seats: list[Seat]) -> None:
        self.seats = seats

    def get_by_ids(self, seat_ids: list[int]) -> list[Seat]:
        return [seat for seat in self.seats if seat.id in seat_ids]


class FakeBookings:
    def __init__(self) -> None:
        self.items: dict[int, Booking] = {}
        self.reserved: set[tuple[int, int]] = set()
        self.next_id = 1

    def add(self, booking: Booking) -> Booking:
        booking.id = self.next_id
        self.next_id += 1
        self.items[booking.id] = booking
        return booking

    def add_seats(self, booking_id: int, showtime_id: int, seat_ids: list[int]) -> None:
        if any((showtime_id, seat_id) in self.reserved for seat_id in seat_ids):
            self.items.pop(booking_id, None)
            raise SeatAlreadyBookedError("At least one seat is already booked for this showtime")
        self.reserved.update((showtime_id, seat_id) for seat_id in seat_ids)

    def get_by_id(self, booking_id: int) -> Booking | None:
        return self.items.get(booking_id)

    def list_by_user_id(self, user_id: int) -> list[Booking]:
        return [booking for booking in self.items.values() if booking.user_id == user_id]

    def booked_seat_ids(self, showtime_id: int) -> set[int]:
        return {seat_id for candidate_showtime_id, seat_id in self.reserved if candidate_showtime_id == showtime_id}

    def has_bookings_for_showtime(self, showtime_id: int) -> bool:
        return any(booking.showtime_id == showtime_id for booking in self.items.values())

    def cancel_and_release_seats(self, booking: Booking) -> None:
        self.reserved.difference_update((booking.showtime_id, seat_id) for seat_id in booking.seat_ids)


class FakeBookingIdempotency:
    def __init__(self) -> None:
        self.committed: dict[tuple[int, str], SavedBookingResponse] = {}
        self.pending: dict[tuple[int, str], tuple[str, dict | None]] = {}

    def claim_or_read(self, user_id: int, key: str, fingerprint: str) -> SavedBookingResponse | None:
        existing = self.committed.get((user_id, key))
        if existing is not None:
            return existing
        if (user_id, key) in self.pending:
            raise RuntimeError("Booking idempotency record is incomplete")
        self.pending[(user_id, key)] = (fingerprint, None)
        return None

    def complete(self, user_id: int, key: str, booking_id: int, response_body: dict) -> None:
        del booking_id
        fingerprint, _ = self.pending[(user_id, key)]
        self.pending[(user_id, key)] = (fingerprint, response_body)

    def commit(self) -> None:
        for pair, (fingerprint, body) in self.pending.items():
            if body is not None:
                self.committed[pair] = SavedBookingResponse(fingerprint, body)
        self.pending.clear()

    def rollback(self) -> None:
        self.pending.clear()


class NoActiveHolds:
    def lock_seats(self, showtime_id, seat_ids):
        del showtime_id, seat_ids

    def now(self):
        return datetime.now(UTC)

    def active_seat_ids(self, showtime_id, now, seat_ids=None):
        del showtime_id, now, seat_ids
        return set()


class FakeUnitOfWork:
    def __init__(self, showtime: Showtime | None, seats: list[Seat]) -> None:
        self.showtimes = FakeShowtimes(showtime)
        self.seats = FakeSeats(seats)
        self.bookings = FakeBookings()
        self.seat_holds = NoActiveHolds()
        self.booking_idempotency = FakeBookingIdempotency()
        self.committed = False
        self.rolled_back = False

    def __enter__(self) -> "FakeUnitOfWork":
        return self

    def __exit__(self, exc_type: object, exc_value: object, traceback: object) -> None:
        del exc_value, traceback
        if exc_type is not None:
            self.rollback()

    def commit(self) -> None:
        self.booking_idempotency.commit()
        self.committed = True

    def rollback(self) -> None:
        self.booking_idempotency.rollback()
        self.rolled_back = True


@pytest.fixture
def fake_uow() -> FakeUnitOfWork:
    showtime = Showtime(id=10, movie_id=1, room_name="ROOM_1", start_time=datetime.now(UTC) + timedelta(hours=2))
    seats = [
        Seat(id=1, room_name="ROOM_1", row="A", number=1),
        Seat(id=2, room_name="ROOM_1", row="A", number=2),
        Seat(id=3, room_name="ROOM_2", row="A", number=1),
    ]
    return FakeUnitOfWork(showtime, seats)


def test_booking_succeeds_and_commits(fake_uow: FakeUnitOfWork) -> None:
    booking = BookingService(fake_uow).create_booking(user_id=7, showtime_id=10, seat_ids=[1, 2])

    assert booking.id == 1
    assert booking.status == BookingStatus.CONFIRMED
    assert booking.seat_ids == [1, 2]
    assert fake_uow.committed is True


def test_booking_rejects_missing_showtime(fake_uow: FakeUnitOfWork) -> None:
    with pytest.raises(ShowtimeNotFoundError):
        BookingService(fake_uow).create_booking(user_id=7, showtime_id=999, seat_ids=[1])


def test_booking_rejects_seat_from_different_room(fake_uow: FakeUnitOfWork) -> None:
    with pytest.raises(SeatDoesNotBelongToRoomError):
        BookingService(fake_uow).create_booking(user_id=7, showtime_id=10, seat_ids=[3])


def test_booking_rejects_an_already_reserved_seat(fake_uow: FakeUnitOfWork) -> None:
    service = BookingService(fake_uow)
    service.create_booking(user_id=7, showtime_id=10, seat_ids=[1])

    with pytest.raises(SeatAlreadyBookedError):
        service.create_booking(user_id=8, showtime_id=10, seat_ids=[1])


def test_user_cannot_read_someone_elses_booking(fake_uow: FakeUnitOfWork) -> None:
    service = BookingService(fake_uow)
    booking = service.create_booking(user_id=7, showtime_id=10, seat_ids=[1])

    with pytest.raises(UnauthorizedBookingAccessError):
        service.get_booking(user_id=8, booking_id=booking.id)


def test_cancel_releases_seats(fake_uow: FakeUnitOfWork) -> None:
    service = BookingService(fake_uow)
    booking = service.create_booking(user_id=7, showtime_id=10, seat_ids=[1])

    cancelled = service.cancel_booking(user_id=7, booking_id=booking.id)

    assert cancelled.status == BookingStatus.CANCELLED
    assert cancelled.seat_ids == []
    replacement = service.create_booking(user_id=8, showtime_id=10, seat_ids=[1])
    assert replacement.id == 2


def test_user_cannot_cancel_someone_elses_booking(fake_uow: FakeUnitOfWork) -> None:
    service = BookingService(fake_uow)
    booking = service.create_booking(user_id=7, showtime_id=10, seat_ids=[1])
    with pytest.raises(UnauthorizedBookingAccessError):
        service.cancel_booking(user_id=8, booking_id=booking.id)


def test_cancel_booking_rejects_started_or_ended_showtime(fake_uow: FakeUnitOfWork) -> None:
    service = BookingService(fake_uow)
    booking = service.create_booking(user_id=7, showtime_id=10, seat_ids=[1])
    assert booking.seat_labels_snapshot == ["A1"]
    assert booking.total_amount_snapshot == 90_000

    fake_uow.showtimes.showtime.start_time = datetime.now(UTC) - timedelta(minutes=5)
    with pytest.raises(InvalidBookingError):
        service.cancel_booking(user_id=7, booking_id=booking.id)


def test_booking_rejects_empty_or_duplicate_seats(fake_uow: FakeUnitOfWork) -> None:
    service = BookingService(fake_uow)

    with pytest.raises(InvalidBookingError):
        service.create_booking(user_id=7, showtime_id=10, seat_ids=[])
    with pytest.raises(InvalidBookingError):
        service.create_booking(user_id=7, showtime_id=10, seat_ids=[1, 1])


def test_booking_rejects_ended_showtime(fake_uow: FakeUnitOfWork) -> None:
    fake_uow.showtimes.showtime.start_time = datetime.now(UTC) - timedelta(hours=2)
    service = BookingService(fake_uow)
    with pytest.raises(InvalidBookingError):
        service.create_booking(user_id=7, showtime_id=10, seat_ids=[1])


def test_idempotent_booking_commits_and_replays_saved_response(fake_uow: FakeUnitOfWork) -> None:
    service = BookingService(fake_uow)

    body, replayed = service.create_idempotent_booking(
        user_id=7, showtime_id=10, seat_ids=[2, 1], key="req-abc-123"
    )
    assert replayed is False
    assert body["id"] == 1
    assert body["seat_ids"] == [2, 1]

    fake_uow.rolled_back = False
    replay_body, was_replayed = service.create_idempotent_booking(
        user_id=7, showtime_id=10, seat_ids=[1, 2], key="req-abc-123"
    )
    assert was_replayed is True
    assert replay_body == body
    assert fake_uow.rolled_back is True
    assert len(fake_uow.bookings.items) == 1


def test_idempotent_booking_rejects_different_payload_with_same_key(fake_uow: FakeUnitOfWork) -> None:
    service = BookingService(fake_uow)
    service.create_idempotent_booking(user_id=7, showtime_id=10, seat_ids=[1], key="req-conflict")

    with pytest.raises(IdempotencyKeyConflictError):
        service.create_idempotent_booking(user_id=7, showtime_id=10, seat_ids=[2], key="req-conflict")


def test_idempotent_booking_rolls_back_claim_on_failure_so_key_can_be_reused(fake_uow: FakeUnitOfWork) -> None:
    service = BookingService(fake_uow)
    service.create_booking(user_id=8, showtime_id=10, seat_ids=[1])

    with pytest.raises(SeatAlreadyBookedError):
        service.create_idempotent_booking(user_id=7, showtime_id=10, seat_ids=[1], key="req-retry")
    assert fake_uow.rolled_back is True

    body, replayed = service.create_idempotent_booking(user_id=7, showtime_id=10, seat_ids=[2], key="req-retry")
    assert replayed is False
    assert body["seat_ids"] == [2]
