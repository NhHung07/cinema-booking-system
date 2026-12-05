from collections.abc import Callable
from datetime import date
from typing import Any

from pydantic import TypeAdapter
from redis import Redis
from redis.exceptions import RedisError

from app.domain.entities.movie import Movie
from app.domain.entities.showtime import Showtime
from app.infrastructure.cache.circuit_breaker import CircuitBreaker, CircuitOpenError
from app.infrastructure.observability import CACHE_OPERATIONS

MOVIES = TypeAdapter(list[Movie])
MOVIE = TypeAdapter(Movie)
SHOWTIMES = TypeAdapter(list[Showtime])


class RedisCatalogCache:
    """Cache danh mục; lỗi kết nối hoặc dữ liệu hỏng được xem như cache miss."""

    def __init__(
        self,
        client: Redis,
        namespace: str,
        ttl: int = 120,
        circuit_breaker: CircuitBreaker | None = None,
    ):
        self._client = client
        self._prefix = f"cinema:catalog:v1:{namespace}:"
        self._ttl = ttl
        self._breaker = circuit_breaker

    @property
    def circuit_breaker(self) -> CircuitBreaker | None:
        return self._breaker

    def close(self) -> None:
        self._client.close()

    def _call_redis[T](self, operation: Callable[[], T]) -> T:
        if self._breaker is not None:
            return self._breaker.call(operation)
        return operation()

    def _read(self, key: str, adapter: TypeAdapter) -> Any:
        try:
            data = self._call_redis(lambda: self._client.get(self._prefix + key))
        except CircuitOpenError:
            CACHE_OPERATIONS.labels("circuit_open").inc()
            return None
        except (RedisError, OSError):
            CACHE_OPERATIONS.labels("error").inc()
            return None

        # Dữ liệu cache sai định dạng được coi là bỏ lỡ để có thể đọc lại từ cơ sở dữ liệu.
        try:
            result = adapter.validate_json(data) if data is not None else None
            CACHE_OPERATIONS.labels("hit" if result is not None else "miss").inc()
            return result
        except (ValueError, TypeError):
            CACHE_OPERATIONS.labels("error").inc()
            return None

    def _write(self, key: str, adapter: TypeAdapter, value: Any) -> None:
        try:
            payload = adapter.dump_json(value)
            self._call_redis(lambda: self._client.set(self._prefix + key, payload, ex=self._ttl))
        except CircuitOpenError:
            CACHE_OPERATIONS.labels("circuit_open").inc()
        except (RedisError, OSError, ValueError, TypeError):
            CACHE_OPERATIONS.labels("write_error").inc()

    def _delete(self, *keys: str) -> None:
        if not keys:
            return
        deleter = getattr(self._client, "delete", None)
        if deleter is None:
            return
        try:
            self._call_redis(lambda: deleter(*(self._prefix + key for key in keys)))
            CACHE_OPERATIONS.labels("invalidate").inc()
        except CircuitOpenError:
            CACHE_OPERATIONS.labels("circuit_open").inc()
        except (RedisError, OSError, ValueError, TypeError):
            CACHE_OPERATIONS.labels("invalidate_error").inc()

    def get_movies(self) -> list[Movie] | None:
        return self._read("movies:list", MOVIES)

    def put_movies(self, movies: list[Movie]) -> None:
        self._write("movies:list", MOVIES, movies)

    def invalidate_movies(self) -> None:
        self._delete("movies:list")

    def get_movie(self, movie_id: int) -> Movie | None:
        return self._read(f"movies:{movie_id}", MOVIE)

    def put_movie(self, movie: Movie) -> None:
        self._write(f"movies:{movie.id}", MOVIE, movie)

    def invalidate_movie(self, movie_id: int) -> None:
        self._delete(f"movies:{movie_id}")

    @staticmethod
    def _showtime_key(movie_id: int | None, show_date: date | None) -> str:
        return f"showtimes:movie={movie_id if movie_id is not None else 'all'}:date={show_date.isoformat() if show_date else 'all'}"

    def get_showtimes(self, movie_id: int | None, show_date: date | None) -> list[Showtime] | None:
        return self._read(self._showtime_key(movie_id, show_date), SHOWTIMES)

    def put_showtimes(self, movie_id: int | None, show_date: date | None, showtimes: list[Showtime]) -> None:
        self._write(self._showtime_key(movie_id, show_date), SHOWTIMES, showtimes)

    def invalidate_showtimes(self) -> None:
        scanner = getattr(self._client, "scan_iter", None)
        deleter = getattr(self._client, "delete", None)
        if scanner is None or deleter is None:
            return

        def delete_showtime_keys() -> bool:
            keys = list(scanner(match=f"{self._prefix}showtimes:*"))
            if keys:
                deleter(*keys)
            return bool(keys)

        try:
            if self._call_redis(delete_showtime_keys):
                CACHE_OPERATIONS.labels("invalidate").inc()
        except CircuitOpenError:
            CACHE_OPERATIONS.labels("circuit_open").inc()
        except (RedisError, OSError, ValueError, TypeError):
            CACHE_OPERATIONS.labels("invalidate_error").inc()
