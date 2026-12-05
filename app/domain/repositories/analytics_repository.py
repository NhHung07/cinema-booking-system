from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class OverviewTotalsRow:
    total_revenue: int
    total_tickets: int
    total_bookings: int
    total_customers: int


@dataclass(frozen=True, slots=True)
class RoomOccupancyAggregate:
    room_name: str
    total_seats: int
    showtimes_count: int
    booked_seats: int
    distinct_booked_showtimes: int


@dataclass(frozen=True, slots=True)
class RevenueTimelineRow:
    booking_date: str
    revenue: int
    tickets: int


@dataclass(frozen=True, slots=True)
class TopMovieRow:
    movie_id: int
    title: str
    poster_url: str | None
    tickets_sold: int
    total_revenue: int


@dataclass(frozen=True, slots=True)
class RecentBookingRow:
    booking_id: int
    customer_name: str
    customer_email: str
    movie_title: str
    showtime_start: datetime
    room_name: str
    seats_count: int
    seat_labels: list[str]
    total_amount: int
    status: str
    created_at: datetime


class AnalyticsRepository(ABC):
    @abstractmethod
    def get_overview_totals(self, start_cutoff: datetime | None) -> OverviewTotalsRow: ...

    @abstractmethod
    def list_room_occupancy(
        self,
        start_cutoff: datetime | None,
        end_cutoff: datetime | None,
    ) -> list[RoomOccupancyAggregate]: ...

    @abstractmethod
    def list_revenue_timeline(self, start_cutoff: datetime | None) -> list[RevenueTimelineRow]: ...

    @abstractmethod
    def list_top_movies(self, start_cutoff: datetime | None, limit: int = 10) -> list[TopMovieRow]: ...

    @abstractmethod
    def list_recent_bookings(self, limit: int = 10) -> list[RecentBookingRow]: ...
