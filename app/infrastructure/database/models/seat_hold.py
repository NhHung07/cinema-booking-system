from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.infrastructure.database.base import Base


class SeatHoldModel(Base):
    __tablename__ = "seat_holds"
    __table_args__ = (
        CheckConstraint("status IN ('ACTIVE', 'RELEASED', 'CONFIRMED')", name="ck_seat_holds_status"),
        CheckConstraint("(status = 'CONFIRMED') = (booking_id IS NOT NULL)",
                        name="ck_seat_holds_confirmed_booking"),
        Index("ix_seat_holds_showtime_status_expiry", "showtime_id", "status", "expires_at"),
        Index("ix_seat_holds_owner_showtime", "user_id", "showtime_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    showtime_id: Mapped[int] = mapped_column(ForeignKey("showtimes.id", ondelete="CASCADE"), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    booking_id: Mapped[int | None] = mapped_column(ForeignKey("bookings.id", ondelete="RESTRICT"), unique=True)
    items: Mapped[list["SeatHoldItemModel"]] = relationship(cascade="all, delete-orphan", passive_deletes=True)


class SeatHoldItemModel(Base):
    __tablename__ = "seat_hold_items"

    hold_id: Mapped[UUID] = mapped_column(ForeignKey("seat_holds.id", ondelete="CASCADE"), primary_key=True)
    seat_id: Mapped[int] = mapped_column(ForeignKey("seats.id", ondelete="RESTRICT"), primary_key=True)
