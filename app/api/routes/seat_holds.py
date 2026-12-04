from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response

from app.api.dependencies import get_booking_user_id, get_seat_hold_service
from app.application.schemas.booking import BookingCreateRequest
from app.application.schemas.seat_hold import SeatHoldResponse
from app.application.services.seat_hold_service import SeatHoldService
from app.infrastructure.observability import record_booking_commit

router = APIRouter(prefix="/seat-holds", tags=["Seat holds"])
BookingUser = Annotated[int, Depends(get_booking_user_id)]
HoldService = Annotated[SeatHoldService, Depends(get_seat_hold_service)]


@router.post("", status_code=201, response_model=SeatHoldResponse)
def create_hold(payload: BookingCreateRequest, response: Response, user_id: BookingUser,
                service: HoldService) -> SeatHoldResponse:
    hold, created = service.create(user_id, payload.showtime_id, payload.seat_ids)
    if not created:
        response.status_code = 200
    return SeatHoldResponse.model_validate(hold)


@router.get("/active", response_model=SeatHoldResponse | None)
def read_active_hold(user_id: BookingUser, service: HoldService,
                     showtime_id: Annotated[int, Query(gt=0)]) -> SeatHoldResponse | None:
    hold = service.active(user_id, showtime_id)
    return SeatHoldResponse.model_validate(hold) if hold is not None else None


@router.get("/{hold_id}", response_model=SeatHoldResponse)
def read_hold(hold_id: UUID, user_id: BookingUser, service: HoldService) -> SeatHoldResponse:
    return SeatHoldResponse.model_validate(service.get(user_id, hold_id))


@router.post("/{hold_id}/confirm", status_code=201, response_model=SeatHoldResponse)
def confirm_hold(hold_id: UUID, response: Response, user_id: BookingUser,
                 service: HoldService) -> SeatHoldResponse:
    hold, created = service.confirm(user_id, hold_id)
    if created:
        record_booking_commit()
    else:
        response.status_code = 200
    return SeatHoldResponse.model_validate(hold)


@router.delete("/{hold_id}", status_code=204)
def release_hold(hold_id: UUID, user_id: BookingUser, service: HoldService) -> Response:
    service.release(user_id, hold_id)
    return Response(status_code=204)
