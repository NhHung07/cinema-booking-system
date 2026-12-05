from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date

from app.domain.entities.showtime import Showtime


class ShowtimeRepository(ABC):
    @abstractmethod
    def lock_schedule(self) -> None: ...

    @abstractmethod
    def list(self, movie_id: int | None = None, show_date: date | None = None) -> list[Showtime]: ...

    @abstractmethod
    def list_room_schedule(self, room_name: str) -> list[tuple[Showtime, int]]: ...

    @abstractmethod
    def get_by_id(self, showtime_id: int) -> Showtime | None: ...

    @abstractmethod
    def lock_by_id(self, showtime_id: int, *, shared: bool = False) -> Showtime | None: ...

    @abstractmethod
    def add(self, showtime: Showtime) -> Showtime: ...

    @abstractmethod
    def update(self, showtime: Showtime) -> Showtime: ...

    @abstractmethod
    def delete(self, showtime_id: int) -> None: ...
