from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.domain.repositories.booking_idempotency_repository import SavedBookingResponse
from app.infrastructure.database.models.booking_idempotency import BookingIdempotencyModel


class SQLAlchemyBookingIdempotencyRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def claim_or_read(self, user_id: int, key: str, fingerprint: str) -> SavedBookingResponse | None:
        model = BookingIdempotencyModel
        dialect = self._session.get_bind().dialect.name
        insert = {"postgresql": pg_insert, "sqlite": sqlite_insert}[dialect]
        claim = (insert(model).values(user_id=user_id, key=key, fingerprint=fingerprint)
                 .on_conflict_do_nothing(index_elements=[model.user_id, model.key])
                 .returning(model.key))
        if self._session.scalar(claim) is not None:
            return None

        # READ COMMITTED gives this separate statement a snapshot that includes the winning commit.
        saved = self._session.get(model, (user_id, key))
        if saved is None or saved.booking_id is None or saved.response_body is None:
            raise RuntimeError("Booking idempotency record is incomplete")
        return SavedBookingResponse(saved.fingerprint, saved.response_body)

    def complete(self, user_id: int, key: str, booking_id: int, response_body: dict) -> None:
        model = BookingIdempotencyModel
        statement = (update(model)
                     .where(model.user_id == user_id, model.key == key, model.booking_id.is_(None))
                     .values(booking_id=booking_id, response_body=response_body)
                     .returning(model.booking_id))
        if self._session.scalar(statement) != booking_id:
            raise RuntimeError("Booking idempotency claim could not be completed")
