from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.domain.entities.seat import RoomSummary, Seat
from app.domain.repositories.seat_repository import SeatRepository
from app.domain.services.pricing import get_room_metadata
from app.infrastructure.database.models import SeatModel
from app.infrastructure.repositories.mappers import to_seat


class SQLAlchemySeatRepository(SeatRepository):
    def __init__(self, session: Session) -> None:
        self._session = session

    def list_by_room(self, room_name: str) -> list[Seat]:
        models = self._session.scalars(
            select(SeatModel).where(SeatModel.room_name == room_name).order_by(SeatModel.row, SeatModel.number)
        ).all()
        return [to_seat(model) for model in models]

    def get_by_ids(self, seat_ids: list[int]) -> list[Seat]:
        if not seat_ids:
            return []
        models = self._session.scalars(select(SeatModel).where(SeatModel.id.in_(seat_ids))).all()
        return [to_seat(model) for model in models]

    def list_rooms(self) -> list[RoomSummary]:
        rows = self._session.execute(
            select(SeatModel.room_name, func.count(SeatModel.id))
            .group_by(SeatModel.room_name)
            .order_by(SeatModel.room_name)
        ).all()
        rooms: list[RoomSummary] = []
        for room_name, seat_count in rows:
            total_seats = int(seat_count or 0)
            display_name, room_type, description = get_room_metadata(room_name, total_seats)
            rooms.append(
                RoomSummary(
                    room_name=room_name,
                    display_name=display_name,
                    room_type=room_type,
                    description=description,
                    total_seats=total_seats,
                )
            )
        return rooms
