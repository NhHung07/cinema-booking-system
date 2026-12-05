from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from app.application.services.catalog_service import CatalogService
from app.core.exceptions import (
    InvalidBookingError,
    MovieNotFoundError,
    SeatHoldConflictError,
    ShowtimeNotFoundError,
)
from app.domain.entities import Movie, Seat, Showtime
from app.domain.entities.seat import RoomSummary
from app.domain.services.pricing import get_room_metadata


class FakeMovies:
    def __init__(self, movies: list[Movie] | None = None) -> None:
        self.items: dict[int, Movie] = {m.id: m for m in (movies or []) if m.id is not None}
        self.next_id = max(self.items.keys(), default=0) + 1
        self.list_calls = 0
        self.get_calls = 0

    def list(self) -> list[Movie]:
        self.list_calls += 1
        return list(self.items.values())

    def get_by_id(self, movie_id: int) -> Movie | None:
        self.get_calls += 1
        return self.items.get(movie_id)

    def add(self, movie: Movie) -> Movie:
        created = Movie(
            id=self.next_id,
            title=movie.title,
            description=movie.description,
            duration_minutes=movie.duration_minutes,
            release_date=movie.release_date,
            poster_url=movie.poster_url,
        )
        self.next_id += 1
        self.items[created.id] = created
        return created

    def update(self, movie: Movie) -> Movie:
        self.items[movie.id] = movie
        return movie

    def delete(self, movie_id: int) -> None:
        self.items.pop(movie_id, None)


class FakeShowtimes:
    def __init__(
        self,
        showtimes: list[Showtime] | None = None,
        movies_ref: FakeMovies | None = None,
    ) -> None:
        self.items: dict[int, Showtime] = {s.id: s for s in (showtimes or []) if s.id is not None}
        self.next_id = max(self.items.keys(), default=0) + 1
        self.list_calls = 0
        self.movies_ref = movies_ref

    def lock_schedule(self) -> None:
        pass

    def list(self, movie_id: int | None = None, show_date: date | None = None) -> list[Showtime]:
        self.list_calls += 1
        results = list(self.items.values())
        if movie_id is not None:
            results = [s for s in results if s.movie_id == movie_id]
        if show_date is not None:
            results = [s for s in results if s.start_time.date() == show_date]
        return results

    def list_room_schedule(self, room_name: str) -> list[tuple[Showtime, int]]:
        results: list[tuple[Showtime, int]] = []
        for s in self.items.values():
            if s.room_name == room_name:
                movie = self.movies_ref.get_by_id(s.movie_id) if self.movies_ref else None
                duration = movie.duration_minutes if movie else 120
                results.append((s, duration))
        return results

    def get_by_id(self, showtime_id: int) -> Showtime | None:
        return self.items.get(showtime_id)

    def lock_by_id(self, showtime_id: int, *, shared: bool = False) -> Showtime | None:
        del shared
        return self.get_by_id(showtime_id)

    def add(self, showtime: Showtime) -> Showtime:
        created = Showtime(
            id=self.next_id,
            movie_id=showtime.movie_id,
            start_time=showtime.start_time,
            room_name=showtime.room_name,
        )
        self.next_id += 1
        self.items[created.id] = created
        return created

    def update(self, showtime: Showtime) -> Showtime:
        self.items[showtime.id] = showtime
        return showtime

    def delete(self, showtime_id: int) -> None:
        self.items.pop(showtime_id, None)


class FakeSeats:
    def __init__(self, seats: list[Seat]) -> None:
        self.seats = seats

    def list_by_room(self, room_name: str) -> list[Seat]:
        return [s for s in self.seats if s.room_name == room_name]

    def list_rooms(self) -> list[RoomSummary]:
        counts: dict[str, int] = {}
        for seat in self.seats:
            counts[seat.room_name] = counts.get(seat.room_name, 0) + 1
        rooms = []
        for room_name in sorted(counts):
            display_name, room_type, desc = get_room_metadata(room_name, counts[room_name])
            rooms.append(RoomSummary(room_name, display_name, room_type, desc, counts[room_name]))
        return rooms


class FakeBookings:
    def __init__(
        self,
        booked_by_showtime: dict[int, set[int]] | None = None,
        showtimes_with_history: set[int] | None = None,
    ) -> None:
        self.booked_by_showtime = booked_by_showtime or {}
        self.showtimes_with_history = showtimes_with_history or set()

    def booked_seat_ids(self, showtime_id: int) -> set[int]:
        return set(self.booked_by_showtime.get(showtime_id, set()))

    def has_bookings_for_showtime(self, showtime_id: int) -> bool:
        return showtime_id in self.showtimes_with_history


class FakeSeatHolds:
    def __init__(self, held_by_showtime: dict[int, set[int]] | None = None) -> None:
        self.held_by_showtime = held_by_showtime or {}

    def now(self) -> datetime:
        return datetime.now(UTC)

    def active_seat_ids(self, showtime_id: int, now: datetime, seat_ids: list[int] | None = None) -> set[int]:
        del now, seat_ids
        return set(self.held_by_showtime.get(showtime_id, set()))

    def unavailable_snapshot(self, showtime_id: int) -> tuple[set[int], set[int]]:
        return set(), set(self.held_by_showtime.get(showtime_id, set()))


class FakeCatalogCache:
    def __init__(self) -> None:
        self.movies_list: list[Movie] | None = None
        self.movie_by_id: dict[int, Movie] = {}
        self.showtimes_by_filter: dict[tuple[int | None, date | None], list[Showtime]] = {}

    def get_movies(self) -> list[Movie] | None:
        return self.movies_list

    def put_movies(self, movies: list[Movie]) -> None:
        self.movies_list = movies

    def invalidate_movies(self) -> None:
        self.movies_list = None

    def get_movie(self, movie_id: int) -> Movie | None:
        return self.movie_by_id.get(movie_id)

    def put_movie(self, movie: Movie) -> None:
        if movie.id is not None:
            self.movie_by_id[movie.id] = movie

    def invalidate_movie(self, movie_id: int) -> None:
        self.movie_by_id.pop(movie_id, None)

    def get_showtimes(self, movie_id: int | None, show_date: date | None) -> list[Showtime] | None:
        return self.showtimes_by_filter.get((movie_id, show_date))

    def put_showtimes(self, movie_id: int | None, show_date: date | None, showtimes: list[Showtime]) -> None:
        self.showtimes_by_filter[(movie_id, show_date)] = showtimes

    def invalidate_showtimes(self) -> None:
        self.showtimes_by_filter.clear()


class FakeCatalogUnitOfWork:
    def __init__(
        self,
        movies: list[Movie] | None = None,
        showtimes: list[Showtime] | None = None,
        seats: list[Seat] | None = None,
        booked: dict[int, set[int]] | None = None,
        held: dict[int, set[int]] | None = None,
        booking_history: set[int] | None = None,
    ) -> None:
        self.movies = FakeMovies(movies)
        self.showtimes = FakeShowtimes(showtimes, movies_ref=self.movies)
        self.seats = FakeSeats(seats or [
            Seat(id=1, room_name="ROOM_1", row="A", number=1),
            Seat(id=2, room_name="ROOM_2", row="A", number=1),
        ])
        self.bookings = FakeBookings(booked, showtimes_with_history=booking_history)
        self.seat_holds = FakeSeatHolds(held)
        self.committed = False

    def __enter__(self) -> "FakeCatalogUnitOfWork":
        return self

    def __exit__(self, exc_type: object, exc_value: object, traceback: object) -> None:
        del exc_type, exc_value, traceback

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        return None


def test_catalog_reads_populate_and_hit_cache() -> None:
    movie = Movie(id=1, title="Interstellar", description="Space", duration_minutes=169, release_date=date(2014, 11, 7))
    showtime = Showtime(id=10, movie_id=1, start_time=datetime.now(UTC) + timedelta(days=1), room_name="ROOM_1")
    uow = FakeCatalogUnitOfWork(movies=[movie], showtimes=[showtime])
    cache = FakeCatalogCache()
    service = CatalogService(uow, cache=cache)

    assert service.list_movies() == [movie]
    assert service.list_movies() == [movie]
    assert uow.movies.list_calls == 1

    assert service.get_movie(1) == movie
    assert service.get_movie(1) == movie
    assert uow.movies.get_calls == 1

    assert service.list_showtimes(movie_id=1) == [showtime]
    assert service.list_showtimes(movie_id=1) == [showtime]
    assert uow.showtimes.list_calls == 1


def test_movie_crud_validates_missing_and_blocks_delete_when_booked_or_held() -> None:
    movie = Movie(id=1, title="Inception", description="Dreams", duration_minutes=148, release_date=date(2010, 7, 16))
    showtime = Showtime(id=10, movie_id=1, start_time=datetime.now(UTC) + timedelta(days=1), room_name="ROOM_1")
    uow = FakeCatalogUnitOfWork(movies=[movie], showtimes=[showtime], booked={10: {1}})
    service = CatalogService(uow)

    with pytest.raises(MovieNotFoundError):
        service.get_movie(999)

    updated = service.update_movie(1, "  Inception Updated  ", "  Desc ", 150, date(2010, 7, 16), " https://x/p.png ")
    assert updated.title == "Inception Updated"
    assert updated.poster_url == "https://x/p.png"

    with pytest.raises(InvalidBookingError):
        service.delete_movie(1)

    uow.bookings.booked_by_showtime.clear()
    uow.seat_holds.held_by_showtime[10] = {1}
    with pytest.raises(SeatHoldConflictError):
        service.delete_movie(1)

    uow.seat_holds.held_by_showtime.clear()
    service.delete_movie(1)
    assert 1 not in uow.movies.items
    assert 10 not in uow.showtimes.items


def test_showtime_crud_validates_room_and_returns_seat_snapshot() -> None:
    movie = Movie(id=1, title="Dune", description="Sci-fi", duration_minutes=166, release_date=date(2024, 3, 1))
    uow = FakeCatalogUnitOfWork(movies=[movie])
    service = CatalogService(uow)

    with pytest.raises(InvalidBookingError):
        service.create_showtime(1, "NO_SUCH_ROOM", datetime.now(UTC) + timedelta(hours=3))

    created = service.create_showtime(1, " ROOM_1 ", datetime.now(UTC) + timedelta(hours=3))
    assert created.room_name == "ROOM_1"

    uow.bookings.booked_by_showtime[created.id] = {1}
    with pytest.raises(InvalidBookingError):
        service.update_showtime(created.id, "ROOM_2", datetime.now(UTC) + timedelta(hours=4))
    with pytest.raises(InvalidBookingError):
        service.delete_showtime(created.id)

    uow.bookings.booked_by_showtime.clear()
    uow.seat_holds.held_by_showtime[created.id] = {1}
    showtime, seats, booked, held = service.get_showtime_seats(created.id)
    assert showtime.id == created.id
    assert [s.id for s in seats] == [1]
    assert booked == set()
    assert held == {1}

    with pytest.raises(ShowtimeNotFoundError):
        service.get_showtime(999)


def test_catalog_cache_invalidates_on_movie_and_showtime_mutations() -> None:
    movie = Movie(id=1, title="Interstellar", description="Space", duration_minutes=120, release_date=date(2014, 11, 7))
    uow = FakeCatalogUnitOfWork(movies=[movie])
    cache = FakeCatalogCache()
    service = CatalogService(uow, cache=cache)

    assert len(service.list_movies()) == 1
    assert service.get_movie(1).title == "Interstellar"

    created = service.create_movie("Dune", "Sci-fi", 150, date(2024, 3, 1))
    assert cache.movies_list is None
    assert len(service.list_movies()) == 2

    service.update_movie(1, "Interstellar IMAX", "Space", 169, date(2014, 11, 7))
    assert cache.movies_list is None
    assert 1 not in cache.movie_by_id

    future_start = datetime.now(UTC) + timedelta(days=2)
    st = service.create_showtime(created.id, "ROOM_1", future_start)
    assert len(service.list_showtimes(movie_id=created.id)) == 1
    assert len(cache.showtimes_by_filter) == 1

    service.update_showtime(st.id, "ROOM_2", future_start + timedelta(hours=3))
    assert cache.showtimes_by_filter == {}

    service.delete_showtime(st.id)
    assert cache.showtimes_by_filter == {}

    service.delete_movie(created.id)
    assert created.id not in cache.movie_by_id
    assert len(service.list_movies()) == 1


def test_catalog_rejects_past_overlapping_showtimes_and_delete_with_booking_history() -> None:
    movie = Movie(id=1, title="Dune", description="Sci-fi", duration_minutes=120, release_date=date(2024, 3, 1))
    uow = FakeCatalogUnitOfWork(movies=[movie])
    service = CatalogService(uow)

    with pytest.raises(InvalidBookingError):
        service.create_showtime(1, "ROOM_1", datetime.now(UTC) - timedelta(minutes=10))

    base_start = datetime.now(UTC) + timedelta(days=1)
    first = service.create_showtime(1, "ROOM_1", base_start)
    # Trùng phòng & giao nhau khung giờ -> bị chặn
    with pytest.raises(InvalidBookingError):
        service.create_showtime(1, "ROOM_1", base_start + timedelta(minutes=60))
    # Cùng giờ nhưng khác phòng -> hợp lệ
    other_room = service.create_showtime(1, "ROOM_2", base_start)
    assert other_room.room_name == "ROOM_2"
    # Nối tiếp ngay sau khi suất trước kết thúc (đúng boundary 120 phút) -> hợp lệ
    back_to_back = service.create_showtime(1, "ROOM_1", base_start + timedelta(minutes=120))
    assert back_to_back.id != first.id

    # A longer runtime must account for every upcoming screening of the same movie.
    with pytest.raises(InvalidBookingError, match="trùng khung giờ"):
        service.update_movie(1, movie.title, movie.description, 121, movie.release_date)
    assert uow.movies.items[1].duration_minutes == 120
    assert service.update_movie(1, movie.title, movie.description, 119, movie.release_date).duration_minutes == 119

    # Chặn sửa suất trùng vào lịch suất nối tiếp
    with pytest.raises(InvalidBookingError):
        service.update_showtime(other_room.id, "ROOM_1", base_start + timedelta(minutes=90))

    # Nếu suất chiếu từng phát sinh đơn (kể cả đã hủy nên booked_seat_ids rỗng) thì chặn xóa
    uow.bookings.showtimes_with_history.add(first.id)
    with pytest.raises(InvalidBookingError):
        service.delete_showtime(first.id)
    with pytest.raises(InvalidBookingError):
        service.delete_movie(1)

    rooms = service.list_rooms()
    assert [r.room_name for r in rooms] == ["ROOM_1", "ROOM_2"]
