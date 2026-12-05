"""Bổ sung dữ liệu demo sau khi chạy `alembic upgrade head`."""

from datetime import UTC, datetime, time, timedelta, timezone
from pathlib import Path
import sys

# Cho phép lệnh tài liệu `python scripts/seed.py` import được package app.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import select, tuple_

from app.core.security import hash_password
from app.domain.entities import Showtime
from app.domain.services.scheduling import screening_windows_overlap
from app.infrastructure.database.models import BookingModel, BookingSeatModel, MovieModel, SeatModel, UserModel
from app.infrastructure.database.session import SessionLocal
from app.infrastructure.repositories.sqlalchemy_showtime_repository import SQLAlchemyShowtimeRepository

DEMO_MOVIES = [
    {
        "title": "Interstellar",
        "description": "Một nhóm nhà thám hiểm du hành qua lỗ sâu không gian để tìm kiếm tương lai cho nhân loại.",
        "duration_minutes": 169,
        "release_date": datetime(2014, 11, 7, tzinfo=UTC).date(),
        "poster_url": "https://images.unsplash.com/photo-1506703719100-a0f3a48c0f86?auto=format&fit=crop&w=700&q=85",
    },
    {
        "title": "Inception",
        "description": "Một kẻ đánh cắp thông tin xâm nhập tiềm thức con người để cấy ghép ý tưởng qua những giấc mơ.",
        "duration_minutes": 148,
        "release_date": datetime(2010, 7, 16, tzinfo=UTC).date(),
        "poster_url": "https://images.unsplash.com/photo-1486406146926-c627a92ad1ab?auto=format&fit=crop&w=700&q=85",
    },
    {
        "title": "Dune: Part Two",
        "description": "Paul Atreides liên minh cùng Chani và tộc người Fremen để trả thù những kẻ đã hủy diệt gia tộc mình.",
        "duration_minutes": 166,
        "release_date": datetime(2024, 3, 1, tzinfo=UTC).date(),
        "poster_url": "https://images.unsplash.com/photo-1509316975850-ff9c5deb0cd9?auto=format&fit=crop&w=700&q=85",
    },
    {
        "title": "Oppenheimer",
        "description": "Câu chuyện về nhà vật lý lý thuyết J. Robert Oppenheimer và dự án Manhattan chế tạo bom nguyên tử.",
        "duration_minutes": 180,
        "release_date": datetime(2023, 7, 21, tzinfo=UTC).date(),
        "poster_url": "https://images.unsplash.com/photo-1518709268805-4e9042af9f23?auto=format&fit=crop&w=700&q=85",
    },
    {
        "title": "The Dark Knight",
        "description": "Hiểm họa Joker trỗi dậy tại Gotham, buộc Người Dơi phải bước qua lằn ranh mỏng manh giữa anh hùng và kẻ trừng phạt.",
        "duration_minutes": 152,
        "release_date": datetime(2008, 7, 18, tzinfo=UTC).date(),
        "poster_url": "https://images.unsplash.com/photo-1509198397868-475647b2a1e5?auto=format&fit=crop&w=700&q=85",
    },
    {
        "title": "Avatar: The Way of Water",
        "description": "Jake Sully và gia đình phải rời bỏ tổ ấm rừng rậm để nương tựa vào các bộ tộc miền biển Pandora trước đợt xâm lăng mới.",
        "duration_minutes": 192,
        "release_date": datetime(2022, 12, 16, tzinfo=UTC).date(),
        "poster_url": "https://images.unsplash.com/photo-1544551763-46a013bb70d5?auto=format&fit=crop&w=700&q=85",
    },
]


def add_demo_showtime(
    showtimes: SQLAlchemyShowtimeRepository, movie: MovieModel, room_name: str, start_time: datetime
) -> Showtime | None:
    if any(
        screening_windows_overlap(start_time, movie.duration_minutes, existing.start_time, duration)
        for existing, duration in showtimes.list_room_schedule(room_name)
    ):
        return None
    return showtimes.add(Showtime(id=None, movie_id=movie.id, room_name=room_name, start_time=start_time))


def main() -> None:
    with SessionLocal() as session:
        showtimes = SQLAlchemyShowtimeRepository(session)
        showtimes.lock_schedule()
        movie_map: dict[str, MovieModel] = {}
        for m_data in DEMO_MOVIES:
            movie = session.scalar(select(MovieModel).where(MovieModel.title == m_data["title"]))
            if movie is None:
                movie = MovieModel(
                    title=m_data["title"],
                    description=m_data["description"],
                    duration_minutes=m_data["duration_minutes"],
                    release_date=m_data["release_date"],
                    poster_url=m_data.get("poster_url"),
                )
                session.add(movie)
                session.flush()
            movie_map[m_data["title"]] = movie

        for room in ("ROOM_1", "ROOM_2"):
            if not session.scalar(select(SeatModel.id).where(SeatModel.room_name == room).limit(1)):
                session.add_all(
                    [SeatModel(room_name=room, row=row, number=number) for row in "ABC" for number in range(1, 6)]
                )

        session.flush()

        now_utc = datetime.now(UTC)
        vn_tz = timezone(timedelta(hours=7))
        today_vn = now_utc.astimezone(vn_tz).date()

        demo_movies = list(movie_map.values())
        slot_times = (time(9, 30), time(13, 15), time(17, 0), time(20, 45))
        rooms = ("ROOM_1", "ROOM_2")
        for day_offset in range(6):
            target_date = today_vn + timedelta(days=day_offset)
            for slot_index, slot_time in enumerate(slot_times):
                st_utc = datetime.combine(target_date, slot_time, tzinfo=vn_tz).astimezone(UTC)
                if st_utc <= now_utc + timedelta(minutes=30):
                    continue
                for room_index, room in enumerate(rooms):
                    movie_index = (day_offset * len(slot_times) + slot_index) * len(rooms) + room_index
                    add_demo_showtime(showtimes, demo_movies[movie_index % len(demo_movies)], room, st_utc)

        # Tạo người dùng mẫu; chạy lại không tạo bản ghi trùng.
        demo_users = [
            ("admin@cinema.com", "admin123", "Quản Trị Viên", "admin"),
            ("demo@gmail.com", "password123", "Người Dùng Thử Nghiệm", "user"),
            ("nguyenvana@gmail.com", "password123", "Nguyễn Văn A", "user"),
            ("tranthib@gmail.com", "password123", "Trần Thị B", "user"),
            ("lequangc@gmail.com", "password123", "Lê Quang C", "user"),
            ("phamthid@gmail.com", "password123", "Phạm Thị D", "user"),
        ]
        user_map: dict[str, UserModel] = {}
        for email, pwd, name, role in demo_users:
            user = session.scalar(select(UserModel).where(UserModel.email == email))
            if user is None:
                user = UserModel(
                    email=email,
                    password_hash=hash_password(pwd),
                    full_name=name,
                    role=role,
                )
                session.add(user)
                session.flush()
            user_map[email] = user

        # Tạo suất chiếu và đơn mẫu trong 7 ngày gần nhất; có thể chạy lại an toàn.
        past_showtime_specs = [
            # (số ngày trước, giờ, phút, tên phim, phòng, [(email, [ghế]), ...])
            (
                6, 14, 0, "Interstellar", "ROOM_1",
                [("demo@gmail.com", [("A", 1), ("A", 2)]), ("nguyenvana@gmail.com", [("B", 3)])]
            ),
            (
                5, 18, 30, "Dune: Part Two", "ROOM_2",
                [("tranthib@gmail.com", [("B", 2), ("B", 3), ("A", 1)])]
            ),
            (
                4, 19, 0, "Oppenheimer", "ROOM_1",
                [("lequangc@gmail.com", [("B", 2), ("B", 4)]), ("phamthid@gmail.com", [("A", 3)])]
            ),
            (
                3, 15, 30, "The Dark Knight", "ROOM_2",
                [("nguyenvana@gmail.com", [("C", 2), ("C", 3)]), ("demo@gmail.com", [("A", 1), ("A", 2)])]
            ),
            (
                2, 20, 0, "Avatar: The Way of Water", "ROOM_1",
                [("tranthib@gmail.com", [("B", 3), ("C", 3)]), ("lequangc@gmail.com", [("A", 4)])]
            ),
            (
                1, 17, 0, "Dune: Part Two", "ROOM_2",
                [("phamthid@gmail.com", [("B", 2), ("B", 3), ("B", 4)]), ("nguyenvana@gmail.com", [("A", 2), ("A", 3)])]
            ),
            (
                0, 11, 0, "Inception", "ROOM_1",
                [("demo@gmail.com", [("B", 3), ("C", 2)]), ("tranthib@gmail.com", [("A", 1)])]
            ),
            (
                0, 19, 30, "Oppenheimer", "ROOM_2",
                [("lequangc@gmail.com", [("C", 3), ("C", 4)]), ("phamthid@gmail.com", [("A", 5)])]
            ),
        ]

        for days_ago, hour, minute, m_title, room, bookings_info in past_showtime_specs:
            movie = movie_map[m_title]
            st_date = datetime.combine(
                now_utc.date() - timedelta(days=days_ago), time(hour, minute), tzinfo=UTC
            )
            if st_date + timedelta(minutes=movie.duration_minutes) > now_utc:
                continue
            st = add_demo_showtime(showtimes, movie, room, st_date)
            if st is None:
                continue

            for u_email, seat_tuples in bookings_info:
                seats = list(session.scalars(select(SeatModel).where(
                    SeatModel.room_name == room,
                    tuple_(SeatModel.row, SeatModel.number).in_(seat_tuples),
                )))
                if not seats:
                    continue
                booking = BookingModel(
                    user_id=user_map[u_email].id,
                    showtime_id=st.id,
                    status="CONFIRMED",
                    created_at=st_date - timedelta(hours=3),
                    booking_seats=[BookingSeatModel(showtime_id=st.id, seat_id=seat.id) for seat in seats],
                )
                session.add(booking)

        session.commit()
    print("Seed data is ready (6 movies, demo accounts, showtimes, and recent bookings).")



if __name__ == "__main__":
    main()
