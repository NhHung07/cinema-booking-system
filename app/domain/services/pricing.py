from typing import Literal

from app.domain.entities.seat import Seat

STANDARD_SEAT_PRICE = 90_000
VIP_SEAT_PRICE = 110_000

SeatTier = Literal["STANDARD", "VIP"]

ROOM_METADATA: dict[str, tuple[str, SeatTier, str]] = {
    "ROOM_1": (
        "Phòng 1 (ROOM_1 - Standard)",
        "STANDARD",
        "Phòng chiếu rộng rãi tiêu chuẩn âm thanh vòm",
    ),
    "ROOM_2": (
        "Phòng 2 (ROOM_2 - VIP)",
        "VIP",
        "Không gian sang trọng, ghế bọc da cao cấp",
    ),
}


def is_vip_seat(row: str, number: int) -> bool:
    """Xác định ghế VIP dựa trên hàng (B/C) và số ghế (2..4)."""
    return row.strip().upper() in ("B", "C") and 2 <= number <= 4


def get_seat_type(row: str, number: int) -> SeatTier:
    return "VIP" if is_vip_seat(row, number) else "STANDARD"


def get_seat_price(row: str, number: int) -> int:
    return VIP_SEAT_PRICE if is_vip_seat(row, number) else STANDARD_SEAT_PRICE


def get_room_metadata(room_name: str, total_seats: int) -> tuple[str, SeatTier, str]:
    normalized = room_name.strip()
    if normalized in ROOM_METADATA:
        return ROOM_METADATA[normalized]
    tier: SeatTier = "VIP" if "VIP" in normalized.upper() else "STANDARD"
    return (
        f"Phòng {normalized}",
        tier,
        f"Phòng chiếu quy mô {total_seats} ghế/suất",
    )


def calculate_seats_snapshot(seats: list[Seat]) -> tuple[list[str], int, int]:
    """Tạo bản chụp nhãn ghế, số lượng và tổng tiền theo quy tắc giá chuẩn."""
    ordered = sorted(seats, key=lambda seat: (seat.row.upper(), seat.number))
    labels = [seat.label for seat in ordered]
    total_amount = sum(get_seat_price(seat.row, seat.number) for seat in ordered)
    return labels, len(ordered), total_amount
