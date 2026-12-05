from dataclasses import replace
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from app.application.services.booking_service import BookingService
from app.core.exceptions import InvalidBookingError, SeatHoldConflictError, SeatHoldNotFoundError
from app.domain.entities.seat_hold import SeatHold
from app.domain.entities.showtime import Showtime
from app.domain.repositories.unit_of_work import UnitOfWork


class SeatHoldService:
    def __init__(self, uow: UnitOfWork, hold_seconds: int, max_seats: int) -> None:
        self._uow = uow
        self._duration = timedelta(seconds=hold_seconds)
        self._max_seats = max_seats

    def create(self, user_id: int, showtime_id: int, seat_ids: list[int]) -> tuple[SeatHold, bool]:
        if not 0 < len(seat_ids) <= self._max_seats or len(set(seat_ids)) != len(seat_ids):
            raise InvalidBookingError(f"Chọn từ 1 đến {self._max_seats} ghế khác nhau")
        seat_ids = sorted(seat_ids)
        with self._uow as uow:
            showtime = BookingService.lock_showtime(uow, showtime_id)
            # Khóa chủ lượt giữ trước, rồi khóa ghế theo thứ tự thống nhất giữa các giao dịch.
            uow.seat_holds.lock_owner(showtime_id, user_id)
            uow.seat_holds.lock_seats(showtime_id, seat_ids)
            now = uow.seat_holds.now()
            existing = uow.seat_holds.get_active(showtime_id, user_id, now)
            if existing:
                if existing.seat_ids == seat_ids:
                    return existing, False
                raise SeatHoldConflictError("active_hold_exists", "Hãy hủy lượt giữ ghế trước khi chọn nhóm khác")
            BookingService.validate_selection(uow, showtime, seat_ids, now)
            if set(seat_ids) & uow.bookings.booked_seat_ids(showtime_id) or uow.seat_holds.active_seat_ids(
                    showtime_id, now, seat_ids):
                raise SeatHoldConflictError("seats_unavailable", "Một hoặc nhiều ghế đã được giữ hoặc đặt")
            # Lượt giữ không được kéo dài quá thời điểm suất chiếu bắt đầu.
            hold = SeatHold(uuid4(), user_id, showtime_id, seat_ids,
                            min(now + self._duration, BookingService.showtime_start(showtime)))
            uow.seat_holds.add(hold)
            uow.commit()
            return hold, True

    def get(self, user_id: int, hold_id: UUID) -> SeatHold:
        with self._uow as uow:
            # Xác nhận đang xử lý vẫn có thể commit sau khi thời hạn giữ ghế đã qua.
            hold, _, _ = self._lock_owned(uow, user_id, hold_id, lock_seats=False)
            return hold

    def active(self, user_id: int, showtime_id: int) -> SeatHold | None:
        with self._uow as uow:
            return uow.seat_holds.get_active(showtime_id, user_id, uow.seat_holds.now())

    def confirm(self, user_id: int, hold_id: UUID) -> tuple[SeatHold, bool]:
        with self._uow as uow:
            hold, showtime, now = self._lock_owned(uow, user_id, hold_id)
            if hold.status == "CONFIRMED":
                return hold, False
            if hold.status == "EXPIRED":
                raise SeatHoldConflictError("hold_expired", "Đã hết thời gian giữ ghế")
            if hold.status == "RELEASED":
                raise SeatHoldConflictError("hold_released", "Lượt giữ ghế đã bị hủy")
            seats = BookingService.validate_and_load_seats(uow, showtime, hold.seat_ids, now)
            booking = BookingService.persist_booking(uow, user_id, hold.showtime_id, hold.seat_ids, seats=seats)
            assert booking.id is not None
            uow.seat_holds.confirm(hold_id, booking.id)
            uow.commit()
            return replace(hold, status="CONFIRMED", booking_id=booking.id), True

    def release(self, user_id: int, hold_id: UUID) -> None:
        with self._uow as uow:
            hold, _, _ = self._lock_owned(uow, user_id, hold_id)
            if hold.status == "CONFIRMED":
                raise SeatHoldConflictError("hold_already_confirmed", "Lượt giữ đã chuyển thành đơn đặt vé")
            if hold.status == "ACTIVE":
                uow.seat_holds.release(hold_id)
                uow.commit()

    @staticmethod
    def _lock_owned(uow: UnitOfWork, user_id: int, hold_id: UUID, *,
                    lock_seats: bool = True) -> tuple[SeatHold, Showtime, datetime]:
        showtime_id = uow.seat_holds.owned_showtime(hold_id, user_id)
        showtime = uow.showtimes.lock_by_id(showtime_id, shared=True) if showtime_id is not None else None
        if showtime is None or showtime_id is None:
            raise SeatHoldNotFoundError("Không tìm thấy lượt giữ ghế")
        uow.seat_holds.lock_owner(showtime_id, user_id)
        hold = uow.seat_holds.get_owned(hold_id, user_id)
        if hold is None:
            raise SeatHoldNotFoundError("Không tìm thấy lượt giữ ghế")
        if lock_seats and hold.status == "ACTIVE":
            uow.seat_holds.lock_seats(showtime_id, hold.seat_ids)
        now = uow.seat_holds.now()
        return SeatHoldService._effective(hold, now), showtime, now

    @staticmethod
    def _effective(hold: SeatHold, now: datetime) -> SeatHold:
        # Suy ra trạng thái hết hạn khi đọc, không cần tác vụ nền cập nhật từng lượt giữ.
        if hold.status == "ACTIVE" and now >= hold.expires_at:
            return replace(hold, status="EXPIRED")
        return hold
