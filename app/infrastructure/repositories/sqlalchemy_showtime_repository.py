from datetime import date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.entities.showtime import Showtime
from app.domain.repositories.showtime_repository import ShowtimeRepository
from app.infrastructure.database.models import ShowtimeModel
from app.infrastructure.repositories.mappers import to_showtime


class SQLAlchemyShowtimeRepository(ShowtimeRepository):
    def __init__(self, session: Session) -> None:
        self._session = session

    def list(self, movie_id: int | None = None, show_date: date | None = None) -> list[Showtime]:
        statement = select(ShowtimeModel)
        if movie_id is not None:
            statement = statement.where(ShowtimeModel.movie_id == movie_id)
        if show_date is not None:
            start = datetime.combine(show_date, time.min)
            end = start + timedelta(days=1)
            statement = statement.where(ShowtimeModel.start_time >= start, ShowtimeModel.start_time < end)
        models = self._session.scalars(statement.order_by(ShowtimeModel.start_time, ShowtimeModel.id)).all()
        return [to_showtime(model) for model in models]

    def get_by_id(self, showtime_id: int) -> Showtime | None:
        model = self._session.get(ShowtimeModel, showtime_id)
        return to_showtime(model) if model else None

    def lock_by_id(self, showtime_id: int, *, shared: bool = False) -> Showtime | None:
        model = self._session.scalar(select(ShowtimeModel).where(ShowtimeModel.id == showtime_id)
                                     .with_for_update(read=shared)
                                     .execution_options(populate_existing=True, cinema_seat_hold_lock=True))
        return to_showtime(model) if model is not None else None

    def add(self, showtime: Showtime) -> Showtime:
        model = ShowtimeModel(
            movie_id=showtime.movie_id,
            room_name=showtime.room_name,
            start_time=showtime.start_time,
        )
        self._session.add(model)
        self._session.flush()
        return to_showtime(model)

    def update(self, showtime: Showtime) -> Showtime:
        model = self._session.get(ShowtimeModel, showtime.id)
        if model is not None:
            model.room_name = showtime.room_name
            model.start_time = showtime.start_time
            self._session.flush()
            return to_showtime(model)
        return showtime

    def delete(self, showtime_id: int) -> None:
        model = self._session.get(ShowtimeModel, showtime_id)
        if model is not None:
            self._session.delete(model)
            self._session.flush()
