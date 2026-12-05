from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.exceptions import SeatAlreadyBookedError
from app.domain.entities.booking import Booking, BookingDetails, BookingStatus
from app.domain.repositories.booking_repository import BookingRepository
from app.domain.services.pricing import calculate_seats_snapshot
from app.infrastructure.database.models import BookingModel, BookingSeatModel, SeatModel, ShowtimeModel
from app.infrastructure.repositories.mappers import to_booking, to_seat


class SQLAlchemyBookingRepository(BookingRepository):
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, booking: Booking) -> Booking:
        model = BookingModel(
            user_id=booking.user_id,
            showtime_id=booking.showtime_id,
            status=booking.status.value,
            seat_labels_snapshot=booking.seat_labels_snapshot,
            seats_count_snapshot=booking.seats_count_snapshot,
            total_amount_snapshot=booking.total_amount_snapshot,
        )
        self._session.add(model)
        self._session.flush()
        return to_booking(model)

    def add_seats(self, booking_id: int, showtime_id: int, seat_ids: list[int]) -> None:
        self._session.add_all(
            [BookingSeatModel(booking_id=booking_id, showtime_id=showtime_id, seat_id=seat_id) for seat_id in seat_ids]
        )
        try:
            self._session.flush()
        except IntegrityError as exc:
            self._session.rollback()
            raise SeatAlreadyBookedError("At least one seat is already booked for this showtime") from exc

    def get_by_id(self, booking_id: int) -> Booking | None:
        model = self._session.scalar(
            select(BookingModel)
            .options(selectinload(BookingModel.booking_seats))
            .execution_options(populate_existing=True)
            .where(BookingModel.id == booking_id)
        )
        return to_booking(model) if model else None

    def list_by_user_id(self, user_id: int) -> list[Booking]:
        models = self._session.scalars(
            select(BookingModel)
            .options(selectinload(BookingModel.booking_seats))
            .where(BookingModel.user_id == user_id)
            .order_by(BookingModel.created_at.desc(), BookingModel.id.desc())
        ).all()
        return [to_booking(model) for model in models]

    def list_details_by_user_id(self, user_id: int) -> list[BookingDetails]:
        models = self._session.scalars(
            select(BookingModel)
            .options(
                selectinload(BookingModel.showtime).selectinload(ShowtimeModel.movie),
                selectinload(BookingModel.booking_seats),
            )
            .where(BookingModel.user_id == user_id)
            .order_by(BookingModel.created_at.desc(), BookingModel.id.desc())
        ).all()

        active_seat_ids = {bs.seat_id for m in models for bs in m.booking_seats}
        seats_by_id: dict[int, SeatModel] = {}
        if active_seat_ids:
            seats_by_id = {
                s.id: s
                for s in self._session.scalars(select(SeatModel).where(SeatModel.id.in_(active_seat_ids))).all()
            }

        results: list[BookingDetails] = []
        for m in models:
            showtime = m.showtime
            movie = showtime.movie if showtime is not None else None
            seat_ids = [bs.seat_id for bs in m.booking_seats]
            if m.booking_seats:
                resolved_seats = [to_seat(seats_by_id[sid]) for sid in seat_ids if sid in seats_by_id]
                labels, _, total_amount = calculate_seats_snapshot(resolved_seats)
            else:
                labels = list(m.seat_labels_snapshot) if m.seat_labels_snapshot is not None else []
                total_amount = int(m.total_amount_snapshot or 0)

            results.append(
                BookingDetails(
                    id=m.id,
                    user_id=m.user_id,
                    showtime_id=m.showtime_id,
                    status=BookingStatus(m.status),
                    created_at=m.created_at,
                    seat_ids=seat_ids,
                    movie_id=movie.id if movie is not None else None,
                    movie_title=movie.title if movie is not None else "Không rõ",
                    poster_url=movie.poster_url if movie is not None else None,
                    room_name=showtime.room_name if showtime is not None else "N/A",
                    start_time=showtime.start_time if showtime is not None else None,
                    seat_labels=labels,
                    total_amount=total_amount,
                )
            )
        return results

    def booked_seat_ids(self, showtime_id: int) -> set[int]:
        ids = self._session.scalars(
            select(BookingSeatModel.seat_id).where(BookingSeatModel.showtime_id == showtime_id)
        ).all()
        return set(ids)

    def has_bookings_for_showtime(self, showtime_id: int) -> bool:
        return (
            self._session.scalar(
                select(BookingModel.id).where(BookingModel.showtime_id == showtime_id).limit(1)
            )
            is not None
        )

    def cancel_and_release_seats(self, booking: Booking) -> None:
        model = self._session.scalar(
            select(BookingModel)
            .options(selectinload(BookingModel.booking_seats))
            .where(BookingModel.id == booking.id)
        )
        if model is not None:
            if model.seats_count_snapshot is None and model.booking_seats:
                seat_ids = [bs.seat_id for bs in model.booking_seats]
                seats = [
                    to_seat(s)
                    for s in self._session.scalars(select(SeatModel).where(SeatModel.id.in_(seat_ids))).all()
                ]
                labels, count, total = calculate_seats_snapshot(seats)
                model.seat_labels_snapshot = labels
                model.seats_count_snapshot = count
                model.total_amount_snapshot = total
                booking.seat_labels_snapshot = labels
                booking.seats_count_snapshot = count
                booking.total_amount_snapshot = total
            self._session.execute(delete(BookingSeatModel).where(BookingSeatModel.booking_id == booking.id))
            model.status = "CANCELLED"
            self._session.flush()
