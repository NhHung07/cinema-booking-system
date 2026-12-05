import hashlib
import json
from datetime import UTC, datetime

from app.application.schemas.booking import BookingResponse
from app.core.exceptions import (
    BookingNotFoundError,
    IdempotencyKeyConflictError,
    InvalidBookingError,
    SeatDoesNotBelongToRoomError,
    SeatHoldConflictError,
    SeatNotFoundError,
    ShowtimeNotFoundError,
    UnauthorizedBookingAccessError,
)
from app.domain.entities.booking import Booking, BookingDetails, BookingStatus
from app.domain.entities.seat import Seat
from app.domain.entities.showtime import Showtime
from app.domain.repositories.unit_of_work import UnitOfWork
from app.domain.services.pricing import calculate_seats_snapshot


class BookingService:
    def __init__(self, unit_of_work: UnitOfWork) -> None:
        self._unit_of_work = unit_of_work

    def create_booking(self, user_id: int, showtime_id: int, seat_ids: list[int]) -> Booking:
        self._validate_seat_ids(seat_ids)
        with self._unit_of_work as uow:
            booking = self._write_booking(uow, user_id, showtime_id, seat_ids)
            uow.commit()
            return booking

    def create_idempotent_booking(self, user_id: int, showtime_id: int,
                                  seat_ids: list[int], key: str) -> tuple[dict, bool]:
        self._validate_seat_ids(seat_ids)
        # Sắp xếp ghế để cùng một lựa chọn luôn tạo cùng dấu vân tay.
        canonical = json.dumps({"showtime_id": showtime_id, "seat_ids": sorted(seat_ids)},
                               sort_keys=True, separators=(",", ":"))
        fingerprint = "v1:" + hashlib.sha256(canonical.encode()).hexdigest()
        with self._unit_of_work as uow:
            saved = uow.booking_idempotency.claim_or_read(user_id, key, fingerprint)
            if saved is not None:
                if saved.fingerprint != fingerprint:
                    raise IdempotencyKeyConflictError("Idempotency-Key was already used with a different booking")
                uow.rollback()  # Lần gửi lại chỉ đọc phản hồi đã được commit.
                return saved.body, True
            booking = self._write_booking(uow, user_id, showtime_id, seat_ids)
            body = BookingResponse.model_validate(booking).model_dump(mode="json")
            uow.booking_idempotency.complete(user_id, key, body["id"], body)
            uow.commit()
            return body, False

    @staticmethod
    def _validate_seat_ids(seat_ids: list[int]) -> None:
        if not seat_ids or len(set(seat_ids)) != len(seat_ids):
            raise InvalidBookingError("At least one unique seat is required")

    @staticmethod
    def _write_booking(uow: UnitOfWork, user_id: int, showtime_id: int, seat_ids: list[int]) -> Booking:
        showtime = BookingService.lock_showtime(uow, showtime_id)
        uow.seat_holds.lock_seats(showtime_id, seat_ids)
        now = uow.seat_holds.now()
        seats = BookingService.validate_and_load_seats(uow, showtime, seat_ids, now)
        if uow.seat_holds.active_seat_ids(showtime_id, now, seat_ids):
            raise SeatHoldConflictError("seats_unavailable", "Một hoặc nhiều ghế đang được giữ")
        return BookingService.persist_booking(uow, user_id, showtime_id, seat_ids, seats=seats)

    @staticmethod
    def lock_showtime(uow: UnitOfWork, showtime_id: int) -> Showtime:
        showtime = uow.showtimes.lock_by_id(showtime_id, shared=True)
        if showtime is None:
            raise ShowtimeNotFoundError("Showtime was not found")
        return showtime

    @staticmethod
    def showtime_start(showtime: Showtime) -> datetime:
        start = showtime.start_time
        return start if start.tzinfo is not None else start.replace(tzinfo=UTC)

    @staticmethod
    def validate_and_load_seats(
        uow: UnitOfWork, showtime: Showtime, seat_ids: list[int], now: datetime
    ) -> list[Seat]:
        if BookingService.showtime_start(showtime) <= now:
            raise InvalidBookingError("Cannot book tickets for an ended or ongoing showtime")

        seats = uow.seats.get_by_ids(seat_ids)
        if {seat.id for seat in seats} != set(seat_ids):
            raise SeatNotFoundError("One or more seats were not found")
        if any(seat.room_name != showtime.room_name for seat in seats):
            raise SeatDoesNotBelongToRoomError("Every seat must belong to the showtime room")
        return seats

    @staticmethod
    def validate_selection(uow: UnitOfWork, showtime: Showtime, seat_ids: list[int], now: datetime) -> None:
        BookingService.validate_and_load_seats(uow, showtime, seat_ids, now)

    @staticmethod
    def persist_booking(
        uow: UnitOfWork,
        user_id: int,
        showtime_id: int,
        seat_ids: list[int],
        *,
        seats: list[Seat] | None = None,
    ) -> Booking:
        resolved_seats = seats if seats is not None else uow.seats.get_by_ids(seat_ids)
        labels, count, total_amount = calculate_seats_snapshot(resolved_seats)
        booking = uow.bookings.add(
            Booking(
                id=None,
                user_id=user_id,
                showtime_id=showtime_id,
                seat_labels_snapshot=labels,
                seats_count_snapshot=count,
                total_amount_snapshot=total_amount,
            )
        )
        if booking.id is None:
            raise InvalidBookingError("Booking repository did not assign an identifier")
        # Ràng buộc duy nhất của PostgreSQL phân xử các giao dịch tranh cùng ghế.
        uow.bookings.add_seats(booking.id, showtime_id, seat_ids)
        booking.seat_ids = list(seat_ids)
        return booking

    def get_user_bookings(self, user_id: int) -> list[Booking]:
        with self._unit_of_work as uow:
            return uow.bookings.list_by_user_id(user_id)

    def get_user_booking_details(self, user_id: int) -> list[BookingDetails]:
        with self._unit_of_work as uow:
            return uow.bookings.list_details_by_user_id(user_id)

    def get_booking(self, user_id: int, booking_id: int) -> Booking:
        with self._unit_of_work as uow:
            booking = uow.bookings.get_by_id(booking_id)
            self._ensure_owner(booking, user_id)
            return booking

    def cancel_booking(self, user_id: int, booking_id: int) -> Booking:
        with self._unit_of_work as uow:
            booking = uow.bookings.get_by_id(booking_id)
            self._ensure_owner(booking, user_id)
            assert booking is not None  # Quyền sở hữu đã được kiểm tra ở trên.
            showtime = self.lock_showtime(uow, booking.showtime_id)
            uow.seat_holds.lock_seats(booking.showtime_id, booking.seat_ids)
            # Đọc lại sau khi lấy khóa vì trạng thái có thể đã thay đổi trong lúc chờ.
            booking = uow.bookings.get_by_id(booking_id)
            self._ensure_owner(booking, user_id)
            assert booking is not None
            if booking.status == BookingStatus.CANCELLED:
                return booking
            if self.showtime_start(showtime) <= uow.seat_holds.now():
                raise InvalidBookingError("Không thể hủy vé cho suất chiếu đã bắt đầu hoặc đã kết thúc")
            uow.bookings.cancel_and_release_seats(booking)
            uow.commit()
            booking.status = BookingStatus.CANCELLED
            booking.seat_ids = []
            return booking

    @staticmethod
    def _ensure_owner(booking: Booking | None, user_id: int) -> None:
        if booking is None:
            raise BookingNotFoundError("Booking was not found")
        if booking.user_id != user_id:
            raise UnauthorizedBookingAccessError("You cannot access another user's booking")
