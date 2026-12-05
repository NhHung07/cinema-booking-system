from datetime import UTC, datetime, timedelta


def utc_datetime(value: datetime) -> datetime:
    return value.astimezone(UTC) if value.tzinfo is not None else value.replace(tzinfo=UTC)


def screening_windows_overlap(
    start: datetime, duration_minutes: int, other_start: datetime, other_duration_minutes: int
) -> bool:
    start = utc_datetime(start)
    other_start = utc_datetime(other_start)
    # Hai suất có thể nối tiếp tại cùng thời điểm kết thúc và bắt đầu.
    return (
        start < other_start + timedelta(minutes=other_duration_minutes)
        and other_start < start + timedelta(minutes=duration_minutes)
    )
