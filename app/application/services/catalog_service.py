from datetime import date, datetime, timedelta

from app.application.ports.catalog_cache import CatalogCache
from app.core.exceptions import InvalidBookingError, MovieNotFoundError, SeatHoldConflictError, ShowtimeNotFoundError
from app.domain.entities import Movie, Seat, Showtime
from app.domain.entities.seat import RoomSummary
from app.domain.repositories.unit_of_work import UnitOfWork
from app.domain.services.scheduling import screening_windows_overlap, utc_datetime


class CatalogService:
    """Các use case cho movie, phòng chiếu và showtime."""

    def __init__(self, unit_of_work: UnitOfWork, cache: CatalogCache | None = None) -> None:
        self._unit_of_work = unit_of_work
        self._cache = cache

    @staticmethod
    def _validate_room_schedule(
        room_name: str,
        start_utc: datetime,
        duration_minutes: int,
        schedule: list[tuple[Showtime, int]],
        *,
        exclude_showtime_id: int | None = None,
    ) -> None:
        for existing, existing_duration in schedule:
            if existing.id == exclude_showtime_id:
                continue
            if screening_windows_overlap(start_utc, duration_minutes, existing.start_time, existing_duration):
                raise InvalidBookingError(f"Phòng chiếu '{room_name}' đã có suất chiếu trùng khung giờ này")

    @staticmethod
    def _require_future_start(uow: UnitOfWork, start_utc: datetime) -> None:
        if start_utc <= utc_datetime(uow.seat_holds.now()):
            raise InvalidBookingError("Thời gian bắt đầu suất chiếu phải ở tương lai")

    @classmethod
    def _validate_duration_increase(cls, uow: UnitOfWork, movie_id: int, duration_minutes: int) -> None:
        now = utc_datetime(uow.seat_holds.now())
        duration = timedelta(minutes=duration_minutes)
        # Tăng thời lượng phim có thể làm các suất hiện tại hoặc tương lai bị chồng lấn.
        affected_rooms = {
            showtime.room_name for showtime in uow.showtimes.list(movie_id=movie_id)
            if utc_datetime(showtime.start_time) + duration > now
        }
        for room_name in sorted(affected_rooms):
            schedule = [
                (showtime, duration_minutes if showtime.movie_id == movie_id else existing_duration)
                for showtime, existing_duration in uow.showtimes.list_room_schedule(room_name)
            ]
            for showtime, _ in schedule:
                start = utc_datetime(showtime.start_time)
                if showtime.movie_id == movie_id and start + duration > now:
                    cls._validate_room_schedule(
                        room_name, start, duration_minutes, schedule, exclude_showtime_id=showtime.id
                    )

    def list_rooms(self) -> list[RoomSummary]:
        with self._unit_of_work as uow:
            return uow.seats.list_rooms()

    def list_movies(self) -> list[Movie]:
        if self._cache is not None:
            cached = self._cache.get_movies()
            if cached is not None:
                return cached
        with self._unit_of_work as uow:
            movies = uow.movies.list()
        if self._cache is not None:
            self._cache.put_movies(movies)
        return movies

    def get_movie(self, movie_id: int) -> Movie:
        if self._cache is not None:
            cached = self._cache.get_movie(movie_id)
            if cached is not None:
                return cached
        with self._unit_of_work as uow:
            movie = uow.movies.get_by_id(movie_id)
            if movie is None:
                raise MovieNotFoundError("Movie was not found")
        if self._cache is not None:
            self._cache.put_movie(movie)
        return movie

    def create_movie(
        self,
        title: str,
        description: str,
        duration_minutes: int,
        release_date: date,
        poster_url: str | None = None,
    ) -> Movie:
        with self._unit_of_work as uow:
            movie = uow.movies.add(
                Movie(
                    id=None,
                    title=title.strip(),
                    description=description.strip(),
                    duration_minutes=duration_minutes,
                    release_date=release_date,
                    poster_url=poster_url.strip() if poster_url else None,
                )
            )
            uow.commit()
        if self._cache is not None:
            self._cache.invalidate_movies()
        return movie

    def create_showtime(self, movie_id: int, room_name: str, start_time: datetime) -> Showtime:
        normalized_room = room_name.strip()
        start_utc = utc_datetime(start_time)
        with self._unit_of_work as uow:
            # Tuần tự hóa thay đổi lịch trước khi kiểm tra và ghi dữ liệu.
            uow.showtimes.lock_schedule()
            movie = uow.movies.get_by_id(movie_id)
            if movie is None:
                raise MovieNotFoundError("Movie was not found")
            seats = uow.seats.list_by_room(normalized_room)
            if not seats:
                raise InvalidBookingError(f"Phòng chiếu '{room_name}' không tồn tại trong hệ thống")
            self._require_future_start(uow, start_utc)
            self._validate_room_schedule(
                normalized_room, start_utc, movie.duration_minutes, uow.showtimes.list_room_schedule(normalized_room)
            )
            showtime = uow.showtimes.add(
                Showtime(
                    id=None,
                    movie_id=movie_id,
                    room_name=normalized_room,
                    start_time=start_utc,
                )
            )
            uow.commit()
        if self._cache is not None:
            self._cache.invalidate_showtimes()
        return showtime

    def update_movie(
        self,
        movie_id: int,
        title: str,
        description: str,
        duration_minutes: int,
        release_date: date,
        poster_url: str | None = None,
    ) -> Movie:
        with self._unit_of_work as uow:
            # Tuần tự hóa thay đổi lịch trước khi kiểm tra và ghi dữ liệu.
            uow.showtimes.lock_schedule()
            movie = uow.movies.get_by_id(movie_id)
            if movie is None:
                raise MovieNotFoundError("Không tìm thấy phim")
            if duration_minutes > movie.duration_minutes:
                self._validate_duration_increase(uow, movie_id, duration_minutes)
            updated = uow.movies.update(
                Movie(
                    id=movie_id,
                    title=title.strip(),
                    description=description.strip(),
                    duration_minutes=duration_minutes,
                    release_date=release_date,
                    poster_url=poster_url.strip() if poster_url else None,
                    created_at=movie.created_at,
                )
            )
            uow.commit()
        if self._cache is not None:
            self._cache.invalidate_movies()
            self._cache.invalidate_movie(movie_id)
        return updated

    def delete_movie(self, movie_id: int) -> None:
        with self._unit_of_work as uow:
            # Tuần tự hóa thay đổi lịch trước khi kiểm tra và ghi dữ liệu.
            uow.showtimes.lock_schedule()
            movie = uow.movies.get_by_id(movie_id)
            if movie is None:
                raise MovieNotFoundError("Không tìm thấy phim")
            showtimes = uow.showtimes.list(movie_id=movie_id)
            for st in sorted(showtimes, key=lambda showtime: showtime.id):
                if uow.showtimes.lock_by_id(st.id) is None:
                    continue
                self._reject_active_holds(uow, st.id)
                if uow.bookings.booked_seat_ids(st.id) or uow.bookings.has_bookings_for_showtime(st.id):
                    raise InvalidBookingError("Không thể xóa phim vì đã có suất chiếu phát sinh giao dịch đặt vé")
            for st in showtimes:
                uow.showtimes.delete(st.id)
            uow.movies.delete(movie_id)
            uow.commit()
        if self._cache is not None:
            self._cache.invalidate_movies()
            self._cache.invalidate_movie(movie_id)
            self._cache.invalidate_showtimes()

    def update_showtime(self, showtime_id: int, room_name: str, start_time: datetime) -> Showtime:
        normalized_room = room_name.strip()
        start_utc = utc_datetime(start_time)
        with self._unit_of_work as uow:
            uow.showtimes.lock_schedule()
            showtime = uow.showtimes.lock_by_id(showtime_id)
            if showtime is None:
                raise ShowtimeNotFoundError("Không tìm thấy suất chiếu")
            movie = uow.movies.get_by_id(showtime.movie_id)
            if movie is None:
                raise MovieNotFoundError("Không tìm thấy phim")
            if normalized_room != showtime.room_name or start_utc != utc_datetime(showtime.start_time):
                self._reject_active_holds(uow, showtime_id)
                if uow.bookings.booked_seat_ids(showtime_id):
                    raise InvalidBookingError("Không thể đổi giờ hoặc phòng chiếu cho suất chiếu đã có vé đặt")
            seats = uow.seats.list_by_room(normalized_room)
            if not seats:
                raise InvalidBookingError(f"Phòng chiếu '{room_name}' không tồn tại trong hệ thống")
            self._require_future_start(uow, start_utc)
            self._validate_room_schedule(
                normalized_room,
                start_utc,
                movie.duration_minutes,
                uow.showtimes.list_room_schedule(normalized_room),
                exclude_showtime_id=showtime_id,
            )
            updated = uow.showtimes.update(
                Showtime(
                    id=showtime_id,
                    movie_id=showtime.movie_id,
                    room_name=normalized_room,
                    start_time=start_utc,
                    created_at=showtime.created_at,
                )
            )
            uow.commit()
        if self._cache is not None:
            self._cache.invalidate_showtimes()
        return updated

    def delete_showtime(self, showtime_id: int) -> None:
        with self._unit_of_work as uow:
            uow.showtimes.lock_schedule()
            showtime = uow.showtimes.lock_by_id(showtime_id)
            if showtime is None:
                raise ShowtimeNotFoundError("Không tìm thấy suất chiếu")
            self._reject_active_holds(uow, showtime_id)
            if uow.bookings.booked_seat_ids(showtime_id) or uow.bookings.has_bookings_for_showtime(showtime_id):
                raise InvalidBookingError("Không thể xóa suất chiếu vì đã từng có giao dịch đặt vé")
            uow.showtimes.delete(showtime_id)
            uow.commit()
        if self._cache is not None:
            self._cache.invalidate_showtimes()

    def list_showtimes(self, movie_id: int | None = None, show_date: date | None = None) -> list[Showtime]:
        if self._cache is not None:
            cached = self._cache.get_showtimes(movie_id, show_date)
            if cached is not None:
                return cached
        with self._unit_of_work as uow:
            showtimes = uow.showtimes.list(movie_id=movie_id, show_date=show_date)
        if self._cache is not None:
            self._cache.put_showtimes(movie_id, show_date, showtimes)
        return showtimes

    @staticmethod
    def _reject_active_holds(uow: UnitOfWork, showtime_id: int) -> None:
        if uow.seat_holds.active_seat_ids(showtime_id, uow.seat_holds.now()):
            raise SeatHoldConflictError("showtime_has_active_holds", "Suất chiếu đang có ghế được giữ")

    def get_showtime(self, showtime_id: int) -> Showtime:
        with self._unit_of_work as uow:
            showtime = uow.showtimes.get_by_id(showtime_id)
            if showtime is None:
                raise ShowtimeNotFoundError("Showtime was not found")
            return showtime

    def get_showtime_seats(self, showtime_id: int) -> tuple[Showtime, list[Seat], set[int], set[int]]:
        with self._unit_of_work as uow:
            showtime = uow.showtimes.get_by_id(showtime_id)
            if showtime is None:
                raise ShowtimeNotFoundError("Showtime was not found")
            seats = uow.seats.list_by_room(showtime.room_name)
            booked_seat_ids, held_seat_ids = uow.seat_holds.unavailable_snapshot(showtime_id)
            return showtime, seats, booked_seat_ids, held_seat_ids
