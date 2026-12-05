from datetime import UTC, datetime, timedelta

from app.application.services.analytics_service import AnalyticsService
from app.domain.repositories.analytics_repository import (
    AnalyticsRepository,
    OverviewTotalsRow,
    RecentBookingRow,
    RevenueTimelineRow,
    RoomOccupancyAggregate,
    TopMovieRow,
)


class FakeAnalyticsRepository(AnalyticsRepository):
    def get_overview_totals(self, start_cutoff: datetime | None) -> OverviewTotalsRow:
        del start_cutoff
        return OverviewTotalsRow(
            total_revenue=200_000,
            total_tickets=2,
            total_bookings=1,
            total_customers=5,
        )

    def list_room_occupancy(
        self,
        start_cutoff: datetime | None,
        end_cutoff: datetime | None,
    ) -> list[RoomOccupancyAggregate]:
        assert (start_cutoff is None) == (end_cutoff is None)
        return [
            RoomOccupancyAggregate(
                room_name="ROOM_1",
                total_seats=15,
                showtimes_count=2,
                booked_seats=6,
                distinct_booked_showtimes=2,
            ),
            RoomOccupancyAggregate(
                room_name="ROOM_2",
                total_seats=15,
                showtimes_count=0,
                booked_seats=0,
                distinct_booked_showtimes=0,
            ),
        ]

    def list_revenue_timeline(self, start_cutoff: datetime | None) -> list[RevenueTimelineRow]:
        del start_cutoff
        today = datetime.now(UTC).date().isoformat()
        return [RevenueTimelineRow(booking_date=today, revenue=200_000, tickets=2)]

    def list_top_movies(self, start_cutoff: datetime | None, limit: int = 10) -> list[TopMovieRow]:
        del start_cutoff, limit
        return [
            TopMovieRow(
                movie_id=1,
                title="Interstellar",
                poster_url=None,
                tickets_sold=2,
                total_revenue=200_000,
            )
        ]

    def list_recent_bookings(self, limit: int = 10) -> list[RecentBookingRow]:
        del limit
        now = datetime.now(UTC)
        return [
            RecentBookingRow(
                booking_id=2,
                customer_name="User B",
                customer_email="b@example.com",
                movie_title="Inception",
                showtime_start=now + timedelta(hours=3),
                room_name="ROOM_2",
                seats_count=2,
                seat_labels=["B2", "B3"],
                total_amount=220_000,
                status="CANCELLED",
                created_at=now,
            )
        ]


def test_analytics_service_computes_overview_without_db() -> None:
    overview = AnalyticsService(FakeAnalyticsRepository()).get_overview(days=7)

    assert overview.summary.total_revenue == 200_000
    assert overview.summary.average_occupancy_rate == 20.0
    assert len(overview.revenue_timeline) == 7
    assert overview.revenue_timeline[-1].revenue == 200_000
    assert overview.room_occupancy[0].total_capacity == 30
    assert overview.room_occupancy[0].occupancy_rate == 20.0
    assert overview.recent_bookings[0].status == "CANCELLED"
    assert overview.recent_bookings[0].seat_labels == ["B2", "B3"]
    assert overview.recent_bookings[0].total_amount == 220_000
