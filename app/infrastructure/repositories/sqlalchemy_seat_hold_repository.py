from datetime import UTC, datetime
from typing import cast
from uuid import UUID

from sqlalchemy import func, literal, select, text, union_all, update
from sqlalchemy.orm import Session, selectinload

from app.domain.entities.seat_hold import HoldStatus, SeatHold
from app.infrastructure.database.models.booking import BookingSeatModel
from app.infrastructure.database.models.seat_hold import SeatHoldItemModel, SeatHoldModel


class SQLAlchemySeatHoldRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def lock_owner(self, showtime_id: int, user_id: int) -> None:
        if self._session.get_bind().dialect.name == "postgresql":
            # Khóa hai số nguyên của PostgreSQL tách biệt với khóa ghế kiểu bigint.
            self._session.execute(text(
                "SELECT pg_advisory_xact_lock(CAST(:showtime AS integer), CAST(:owner AS integer))"
            ).execution_options(cinema_seat_hold_lock=True), {"showtime": showtime_id, "owner": user_id})

    def lock_seats(self, showtime_id: int, seat_ids: list[int]) -> None:
        if self._session.get_bind().dialect.name != "postgresql":
            return
        # Chỉ tạo khóa cho ID nằm trong miền của cột ghế PostgreSQL.
        # ID ngoài miền sẽ bị bước kiểm tra lựa chọn từ chối qua lỗi API thông thường.
        keys = [(showtime_id << 32) | seat_id for seat_id in seat_ids if 0 < seat_id < (1 << 31)]
        # Lấy khóa theo thứ tự tăng dần để giảm nguy cơ deadlock giữa các giao dịch.
        if keys:
            self._session.execute(text(
                "SELECT pg_advisory_xact_lock(seat_key) "
                "FROM unnest(CAST(:keys AS bigint[])) AS seats(seat_key) ORDER BY seat_key"
            ).execution_options(cinema_seat_hold_lock=True), {"keys": keys})

    def now(self) -> datetime:
        if self._session.get_bind().dialect.name == "postgresql":
            return self._session.execute(select(func.clock_timestamp())).scalar_one()
        # SQLite phục vụ kiểm thử API cục bộ; PostgreSQL xử lý tranh chấp thực tế.
        return datetime.now(UTC)

    def owned_showtime(self, hold_id: UUID, user_id: int) -> int | None:
        return self._session.scalar(select(SeatHoldModel.showtime_id).where(
            SeatHoldModel.id == hold_id, SeatHoldModel.user_id == user_id))

    def get_owned(self, hold_id: UUID, user_id: int) -> SeatHold | None:
        row = self._session.scalar(select(SeatHoldModel).options(selectinload(SeatHoldModel.items)).where(
            SeatHoldModel.id == hold_id, SeatHoldModel.user_id == user_id))
        return self._entity(row) if row is not None else None

    def get_active(self, showtime_id: int, user_id: int, now: datetime) -> SeatHold | None:
        row = self._session.scalars(select(SeatHoldModel).options(selectinload(SeatHoldModel.items)).where(
            SeatHoldModel.showtime_id == showtime_id, SeatHoldModel.user_id == user_id,
            SeatHoldModel.status == "ACTIVE", SeatHoldModel.expires_at > now)).one_or_none()
        return self._entity(row) if row is not None else None

    def active_seat_ids(self, showtime_id: int, now: datetime, seat_ids: list[int] | None = None) -> set[int]:
        statement = (select(SeatHoldItemModel.seat_id).join(SeatHoldModel)
                     .where(SeatHoldModel.showtime_id == showtime_id, SeatHoldModel.status == "ACTIVE",
                            SeatHoldModel.expires_at > now))
        if seat_ids is not None:
            statement = statement.where(SeatHoldItemModel.seat_id.in_(seat_ids))
        return set(self._session.scalars(statement))

    def unavailable_snapshot(self, showtime_id: int) -> tuple[set[int], set[int]]:
        # Một câu lệnh nhìn thấy toàn bộ chuyển đổi từ giữ ghế sang đặt vé trước hoặc sau commit.
        now = (func.statement_timestamp() if self._session.get_bind().dialect.name == "postgresql"
               else datetime.now(UTC))
        booked = select(BookingSeatModel.seat_id, literal("BOOKED")).where(
            BookingSeatModel.showtime_id == showtime_id)
        held = (select(SeatHoldItemModel.seat_id, literal("HELD")).join(SeatHoldModel)
                .where(SeatHoldModel.showtime_id == showtime_id, SeatHoldModel.status == "ACTIVE",
                       SeatHoldModel.expires_at > now))
        booked_ids, held_ids = set(), set()
        for seat_id, status in self._session.execute(union_all(booked, held)):
            (booked_ids if status == "BOOKED" else held_ids).add(seat_id)
        return booked_ids, held_ids

    def add(self, hold: SeatHold) -> None:
        self._session.add(SeatHoldModel(
            id=hold.hold_id, user_id=hold.user_id, showtime_id=hold.showtime_id,
            expires_at=hold.expires_at, status="ACTIVE",
            items=[SeatHoldItemModel(seat_id=seat_id) for seat_id in hold.seat_ids],
        ))

    def confirm(self, hold_id: UUID, booking_id: int) -> None:
        self._transition(hold_id, "CONFIRMED", booking_id)

    def release(self, hold_id: UUID) -> None:
        self._transition(hold_id, "RELEASED", None)

    def _transition(self, hold_id: UUID, status: str, booking_id: int | None) -> None:
        self._session.execute(update(SeatHoldModel).where(SeatHoldModel.id == hold_id,
                                                         SeatHoldModel.status == "ACTIVE")
                              .values(status=status, booking_id=booking_id).returning(SeatHoldModel.id)).scalar_one()

    @staticmethod
    def _entity(row: SeatHoldModel) -> SeatHold:
        expiry = row.expires_at
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=UTC)
        return SeatHold(row.id, row.user_id, row.showtime_id, sorted(item.seat_id for item in row.items),
                        expiry, cast(HoldStatus, row.status), row.booking_id)
