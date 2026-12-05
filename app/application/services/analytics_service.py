from datetime import UTC, datetime, time, timedelta

from app.application.schemas.analytics import (
    AnalyticsOverviewResponse,
    DashboardSummary,
    RecentBookingItem,
    RevenueTimelinePoint,
    RoomOccupancyStats,
    TopMovieStats,
)
from app.domain.repositories.analytics_repository import (
    AnalyticsRepository,
    RevenueTimelineRow,
    RoomOccupancyAggregate,
)


class AnalyticsService:
    """Tổng hợp số liệu báo cáo quản trị từ AnalyticsRepository."""

    def __init__(self, repository: AnalyticsRepository) -> None:
        self._repository = repository

    def get_overview(self, days: int | None = 7) -> AnalyticsOverviewResponse:
        now = datetime.now(UTC)
        start_cutoff, end_cutoff = self._resolve_window(now, days)

        totals = self._repository.get_overview_totals(start_cutoff)
        room_aggregates = self._repository.list_room_occupancy(start_cutoff, end_cutoff)
        room_stats = self._build_room_occupancy(room_aggregates)
        avg_occupancy_rate = self._compute_average_occupancy(room_stats)

        summary = DashboardSummary(
            total_revenue=totals.total_revenue,
            total_tickets=totals.total_tickets,
            total_bookings=totals.total_bookings,
            total_customers=totals.total_customers,
            average_occupancy_rate=avg_occupancy_rate,
        )

        timeline_rows = self._repository.list_revenue_timeline(start_cutoff)
        timeline = self._build_timeline(now, days, timeline_rows)

        top_movies = [
            TopMovieStats(
                movie_id=row.movie_id,
                title=row.title,
                poster_url=row.poster_url,
                tickets_sold=row.tickets_sold,
                total_revenue=row.total_revenue,
            )
            for row in self._repository.list_top_movies(start_cutoff, limit=10)
        ]

        recent_bookings = [
            RecentBookingItem(
                booking_id=row.booking_id,
                customer_name=row.customer_name,
                customer_email=row.customer_email,
                movie_title=row.movie_title,
                showtime_start=row.showtime_start,
                room_name=row.room_name,
                seats_count=row.seats_count,
                seat_labels=row.seat_labels,
                total_amount=row.total_amount,
                status=row.status,
                created_at=row.created_at,
            )
            for row in self._repository.list_recent_bookings(limit=10)
        ]

        return AnalyticsOverviewResponse(
            summary=summary,
            revenue_timeline=timeline,
            top_movies=top_movies,
            room_occupancy=room_stats,
            recent_bookings=recent_bookings,
        )

    @staticmethod
    def _resolve_window(now: datetime, days: int | None) -> tuple[datetime | None, datetime | None]:
        if days is None or days <= 0:
            return None, None
        start_date = now.date() - timedelta(days=days - 1)
        start_cutoff = datetime.combine(start_date, time.min, tzinfo=UTC)
        # Giới hạn cận trên theo ngày hiện tại (+24h cho các suất sắp chiếu trong ngày) để đồng nhất tử & mẫu.
        end_cutoff = now + timedelta(days=1)
        return start_cutoff, end_cutoff

    @staticmethod
    def _build_room_occupancy(aggregates: list[RoomOccupancyAggregate]) -> list[RoomOccupancyStats]:
        stats: list[RoomOccupancyStats] = []
        for row in aggregates:
            # Bảo đảm sức chứa không bỏ sót suất đã có ghế được đặt.
            effective_showtimes = max(
                row.showtimes_count,
                row.distinct_booked_showtimes,
                1 if row.booked_seats > 0 else 0,
            )
            total_capacity = row.total_seats * effective_showtimes
            occ_rate = (
                round(min(100.0, (row.booked_seats / total_capacity * 100)), 1)
                if total_capacity > 0
                else 0.0
            )
            stats.append(
                RoomOccupancyStats(
                    room_name=row.room_name,
                    total_seats=row.total_seats,
                    booked_seats=row.booked_seats,
                    total_capacity=total_capacity,
                    occupancy_rate=occ_rate,
                )
            )
        return stats

    @staticmethod
    def _compute_average_occupancy(room_stats: list[RoomOccupancyStats]) -> float:
        total_cap = sum(r.total_capacity for r in room_stats)
        total_booked = sum(r.booked_seats for r in room_stats)
        return round((total_booked / total_cap * 100), 1) if total_cap > 0 else 0.0

    @staticmethod
    def _build_timeline(
        now: datetime,
        days: int | None,
        rows: list[RevenueTimelineRow],
    ) -> list[RevenueTimelinePoint]:
        if days is None or days <= 0:
            return [
                RevenueTimelinePoint(
                    date=row.booking_date,
                    revenue=row.revenue,
                    tickets=row.tickets,
                )
                for row in rows
            ]

        today_d = now.date()
        # Điền giá trị 0 cho ngày không phát sinh vé để biểu đồ không bị đứt quãng.
        date_points: dict[str, dict[str, int]] = {
            (today_d - timedelta(days=i)).isoformat(): {"revenue": 0, "tickets": 0}
            for i in range(days - 1, -1, -1)
        }
        for row in rows:
            date_points[row.booking_date] = {
                "revenue": row.revenue,
                "tickets": row.tickets,
            }
        return [
            RevenueTimelinePoint(date=k, revenue=v["revenue"], tickets=v["tickets"])
            for k, v in sorted(date_points.items())
        ]
