import re
from time import perf_counter
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, status
from fastapi.responses import JSONResponse

from app.api.dependencies import CurrentUser, get_booking_service, get_booking_user_id
from app.application.schemas.booking import BookingCreateRequest, BookingDetailResponse, BookingResponse
from app.application.services.booking_service import BookingService
from app.core.exceptions import IdempotencyKeyConflictError, InvalidIdempotencyKeyError
from app.infrastructure.observability import (
    BOOKING_IDEMPOTENCY, BOOKING_TIMING, booking_scope, booking_stage, record_booking_commit,
)

router = APIRouter(prefix="/bookings", tags=["Bookings"])


@router.post(
    "",
    response_model=BookingResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Book one or more seats",
)
def create_booking(
    http_request: Request,
    request: BookingCreateRequest,
    user_id: Annotated[int, Depends(get_booking_user_id)],
    service: Annotated[BookingService, Depends(get_booking_service)],
    idempotency_keys: Annotated[list[str] | None, Header(alias="Idempotency-Key")] = None,
) -> BookingResponse | JSONResponse:
    auth_done = getattr(http_request.state, "booking_auth_done", None)
    if auth_done is not None:
        BOOKING_TIMING.labels("auth_to_handler", "ok").observe(perf_counter() - auth_done)
    with booking_stage("booking_service"):
        if idempotency_keys is not None:
            if len(idempotency_keys) != 1 or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", idempotency_keys[0]):
                raise InvalidIdempotencyKeyError("Supply one Idempotency-Key with 1 to 128 allowed ASCII characters")
            try:
                body, replayed = service.create_idempotent_booking(
                    user_id, request.showtime_id, request.seat_ids, idempotency_keys[0])
            except IdempotencyKeyConflictError:
                _count_keyed_outcome("conflict")
                raise
            except Exception:
                _count_keyed_outcome("error")
                raise
            if not replayed:
                record_booking_commit()
            _count_keyed_outcome("replayed" if replayed else "created")
            return JSONResponse(body, status_code=201, headers={"Idempotency-Replayed": "true"} if replayed else None)
        booking = service.create_booking(user_id, request.showtime_id, request.seat_ids)
        record_booking_commit()
    return BookingResponse.model_validate(booking)


def _count_keyed_outcome(outcome: str) -> None:
    if booking_scope.get():
        BOOKING_IDEMPOTENCY.labels(outcome).inc()


@router.get("/me", response_model=list[BookingDetailResponse], summary="List the current user's bookings")
def get_my_bookings(
    current_user: CurrentUser,
    service: Annotated[BookingService, Depends(get_booking_service)],
) -> list[BookingDetailResponse]:
    return [
        BookingDetailResponse.model_validate(booking, from_attributes=True)
        for booking in service.get_user_booking_details(current_user.id)
    ]


@router.get("/{booking_id}", response_model=BookingResponse, summary="Get one of your bookings")
def get_booking(
    booking_id: int,
    current_user: CurrentUser,
    service: Annotated[BookingService, Depends(get_booking_service)],
) -> BookingResponse:
    return BookingResponse.model_validate(service.get_booking(current_user.id, booking_id))


@router.delete("/{booking_id}", response_model=BookingResponse, summary="Cancel a booking and release its seats")
def cancel_booking(
    booking_id: int,
    current_user: CurrentUser,
    service: Annotated[BookingService, Depends(get_booking_service)],
) -> BookingResponse:
    return BookingResponse.model_validate(service.cancel_booking(current_user.id, booking_id))
