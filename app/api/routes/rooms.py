from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.dependencies import get_catalog_service
from app.application.schemas.catalog import RoomResponse
from app.application.services.catalog_service import CatalogService

router = APIRouter(prefix="/rooms", tags=["Showtimes"])


@router.get("", response_model=list[RoomResponse], summary="List available cinema rooms")
def list_rooms(service: Annotated[CatalogService, Depends(get_catalog_service)]) -> list[RoomResponse]:
    return [RoomResponse.model_validate(room, from_attributes=True) for room in service.list_rooms()]
