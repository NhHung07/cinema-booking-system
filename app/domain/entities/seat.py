from dataclasses import dataclass


@dataclass(slots=True)
class Seat:
    id: int | None
    room_name: str
    row: str
    number: int

    @property
    def label(self) -> str:
        return f"{self.row}{self.number}"


@dataclass(frozen=True, slots=True)
class RoomSummary:
    room_name: str
    display_name: str
    room_type: str
    description: str
    total_seats: int
