from datetime import datetime

from sqlalchemy import and_, case, desc, func, select
from sqlalchemy.orm import Session, selectinload

from app.domain.repositories.analytics_repository import (
    AnalyticsRepository,
    OverviewTotalsRow,
    RecentBookingRow,
    RevenueTimelineRow,
    RoomOccupancyAggregate,
    TopMovieRow,
)
from app.domain.services.pricing import (
    STANDARD_SEAT_PRICE,
    VIP_SEAT_PRICE,
    calculate_seats_snapshot,
)
from app.infrastructure.database.models import (
    BookingModel,
    BookingSeatModel,
    MovieModel,
    SeatModel,
    ShowtimeModel,
    UserModel,
)
from app.infrastructure.repositories.mappers import to_seat


# Giữ biểu thức giá SQL nhất quán với quy tắc phân loại ghế ở tầng nghiệp vụ.
def _seat_price_expr():
    return case(
        (
            and_(
                func.upper(SeatModel.row).in_(["B", "C"]),
                SeatModel.number.between(2, 4),
            ),
            VIP_SEAT_PRICE,
        ),
        else_=STANDARD_SEAT_PRICE,
    )


class SQLAlchemyAnalyticsRepository(AnalyticsRepository):
    def __init__(self, session: Session) -> None:
        self._session = session

    def get_overview_totals(self, start_cutoff: datetime | None) -> OverviewTotalsRow:
        seat_price_expr = _seat_price_expr()
        rev_tickets_query = (
            select(
                func.coalesce(func.sum(seat_price_expr), 0),
                func.count(BookingSeatModel.id),
            )
            .select_from(BookingModel)
            .join(BookingSeatModel, BookingSeatModel.booking_id == BookingModel.id)
            .join(SeatModel, SeatModel.id == BookingSeatModel.seat_id)
            .where(BookingModel.status == "CONFIRMED")
        )
        if start_cutoff is not None:
            rev_tickets_query = rev_tickets_query.where(BookingModel.created_at >= start_cutoff)
        rev_val, tickets_val = self._session.execute(rev_tickets_query).one()

        bookings_query = (
            select(func.count(BookingModel.id))
            .select_from(BookingModel)
            .where(BookingModel.status == "CONFIRMED")
        )
        if start_cutoff is not None:
            bookings_query = bookings_query.where(BookingModel.created_at >= start_cutoff)
        total_bookings = int(self._session.scalar(bookings_query) or 0)

        total_customers = int(
            self._session.scalar(
                select(func.count(UserModel.id)).where(UserModel.role != "admin")
            )
            or 0
        )
        return OverviewTotalsRow(
            total_revenue=int(rev_val or 0),
            total_tickets=int(tickets_val or 0),
            total_bookings=total_bookings,
            total_customers=total_customers,
        )

    def list_room_occupancy(
        self,
        start_cutoff: datetime | None,
        end_cutoff: datetime | None,
    ) -> list[RoomOccupancyAggregate]:
        # Lấy sức chứa từng phòng riêng để vẫn hiển thị phòng chưa có suất hoặc vé.
        seat_rows = self._session.execute(
            select(SeatModel.room_name, func.count(SeatModel.id))
            .group_by(SeatModel.room_name)
            .order_by(SeatModel.room_name)
        ).all()
        if not seat_rows:
            return []

        showtime_query = select(
            ShowtimeModel.room_name,
            func.count(ShowtimeModel.id),
        ).group_by(ShowtimeModel.room_name)
        if start_cutoff is not None:
            showtime_query = showtime_query.where(ShowtimeModel.start_time >= start_cutoff)
        if end_cutoff is not None:
            showtime_query = showtime_query.where(ShowtimeModel.start_time <= end_cutoff)
        showtimes_by_room = {
            room_name: int(count or 0)
            for room_name, count in self._session.execute(showtime_query).all()
        }

        booked_query = (
            select(
                ShowtimeModel.room_name,
                func.count(BookingSeatModel.id),
                func.count(func.distinct(BookingModel.showtime_id)),
            )
            .select_from(BookingModel)
            .join(BookingSeatModel, BookingSeatModel.booking_id == BookingModel.id)
            .join(ShowtimeModel, ShowtimeModel.id == BookingModel.showtime_id)
            .where(BookingModel.status == "CONFIRMED")
            .group_by(ShowtimeModel.room_name)
        )
        if start_cutoff is not None:
            booked_query = booked_query.where(ShowtimeModel.start_time >= start_cutoff)
        if end_cutoff is not None:
            booked_query = booked_query.where(ShowtimeModel.start_time <= end_cutoff)
        booked_by_room = {
            room_name: (int(seats_count or 0), int(distinct_showtimes or 0))
            for room_name, seats_count, distinct_showtimes in self._session.execute(booked_query).all()
        }

        aggregates: list[RoomOccupancyAggregate] = []
        for room_name, total_seats in seat_rows:
            booked_seats, distinct_booked_st = booked_by_room.get(room_name, (0, 0))
            aggregates.append(
                RoomOccupancyAggregate(
                    room_name=room_name,
                    total_seats=int(total_seats or 0),
                    showtimes_count=showtimes_by_room.get(room_name, 0),
                    booked_seats=booked_seats,
                    distinct_booked_showtimes=distinct_booked_st,
                )
            )
        return aggregates

    def list_revenue_timeline(self, start_cutoff: datetime | None) -> list[RevenueTimelineRow]:
        seat_price_expr = _seat_price_expr()
        timeline_query = (
            select(
                func.date(BookingModel.created_at).label("booking_date"),
                func.coalesce(func.sum(seat_price_expr), 0).label("revenue"),
                func.count(BookingSeatModel.id).label("tickets"),
            )
            .select_from(BookingModel)
            .join(BookingSeatModel, BookingSeatModel.booking_id == BookingModel.id)
            .join(SeatModel, SeatModel.id == BookingSeatModel.seat_id)
            .where(BookingModel.status == "CONFIRMED")
        )
        if start_cutoff is not None:
            timeline_query = timeline_query.where(BookingModel.created_at >= start_cutoff)
        timeline_query = timeline_query.group_by("booking_date").order_by("booking_date")
        return [
            RevenueTimelineRow(
                booking_date=str(row.booking_date)[:10],
                revenue=int(row.revenue or 0),
                tickets=int(row.tickets or 0),
            )
            for row in self._session.execute(timeline_query).all()
        ]

    def list_top_movies(self, start_cutoff: datetime | None, limit: int = 10) -> list[TopMovieRow]:
        seat_price_expr = _seat_price_expr()
        top_movies_query = (
            select(
                MovieModel.id.label("movie_id"),
                MovieModel.title.label("title"),
                MovieModel.poster_url.label("poster_url"),
                func.count(BookingSeatModel.id).label("tickets_sold"),
                func.coalesce(func.sum(seat_price_expr), 0).label("total_revenue"),
            )
            .select_from(MovieModel)
            .join(ShowtimeModel, ShowtimeModel.movie_id == MovieModel.id)
            .join(BookingModel, BookingModel.showtime_id == ShowtimeModel.id)
            .join(BookingSeatModel, BookingSeatModel.booking_id == BookingModel.id)
            .join(SeatModel, SeatModel.id == BookingSeatModel.seat_id)
            .where(BookingModel.status == "CONFIRMED")
        )
        if start_cutoff is not None:
            top_movies_query = top_movies_query.where(BookingModel.created_at >= start_cutoff)
        top_movies_query = (
            top_movies_query.group_by(MovieModel.id, MovieModel.title, MovieModel.poster_url)
            .order_by(desc("total_revenue"), desc("tickets_sold"))
            .limit(limit)
        )
        return [
            TopMovieRow(
                movie_id=row.movie_id,
                title=row.title,
                poster_url=row.poster_url,
                tickets_sold=int(row.tickets_sold or 0),
                total_revenue=int(row.total_revenue or 0),
            )
            for row in self._session.execute(top_movies_query).all()
        ]

    def list_recent_bookings(self, limit: int = 10) -> list[RecentBookingRow]:
        recent_models = self._session.scalars(
            select(BookingModel)
            .options(
                selectinload(BookingModel.user),
                selectinload(BookingModel.showtime).selectinload(ShowtimeModel.movie),
                selectinload(BookingModel.booking_seats),
            )
            .order_by(BookingModel.created_at.desc(), BookingModel.id.desc())
            .limit(limit)
        ).all()

        # Tải ghế theo lô để tránh truy vấn riêng cho từng đơn đặt vé.
        seat_ids = {bs.seat_id for b in recent_models for bs in b.booking_seats}
        seats_by_id: dict[int, SeatModel] = {}
        if seat_ids:
            seats_by_id = {
                s.id: s
                for s in self._session.scalars(select(SeatModel).where(SeatModel.id.in_(seat_ids))).all()
            }

        items: list[RecentBookingRow] = []
        for b in recent_models:
            if b.booking_seats:
                resolved_seats = [to_seat(seats_by_id[bs.seat_id]) for bs in b.booking_seats if bs.seat_id in seats_by_id]
                labels, seats_count, total_amount = calculate_seats_snapshot(resolved_seats)
            else:
                # Ghế của đơn đã hủy có thể đã được giải phóng; dùng bản chụp còn lưu.
                labels = list(b.seat_labels_snapshot) if b.seat_labels_snapshot is not None else []
                seats_count = int(b.seats_count_snapshot if b.seats_count_snapshot is not None else len(labels))
                total_amount = int(b.total_amount_snapshot or 0)

            items.append(
                RecentBookingRow(
                    booking_id=b.id,
                    customer_name=b.user.full_name if b.user else "Khách hàng",
                    customer_email=b.user.email if b.user else "",
                    movie_title=b.showtime.movie.title if b.showtime and b.showtime.movie else "Không rõ",
                    showtime_start=b.showtime.start_time if b.showtime else b.created_at,
                    room_name=b.showtime.room_name if b.showtime else "N/A",
                    seats_count=seats_count,
                    seat_labels=labels,
                    total_amount=total_amount,
                    status=b.status,
                    created_at=b.created_at,
                )
            )
        return items
