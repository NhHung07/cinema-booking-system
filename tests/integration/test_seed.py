from datetime import UTC, date, datetime, timedelta

from sqlalchemy import func, select

from app.infrastructure.database.models import BookingModel, MovieModel, ShowtimeModel, UserModel
from scripts import seed


def test_demo_seed_only_inserts_missing_records(session_factory, monkeypatch):
    fixed_now = datetime(2030, 1, 3, 1, tzinfo=UTC)

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_now.astimezone(tz) if tz is not None else fixed_now.replace(tzinfo=None)

    monkeypatch.setattr(seed, "datetime", FixedDateTime)
    monkeypatch.setattr(seed, "SessionLocal", session_factory)
    monkeypatch.setattr(seed, "hash_password", lambda password: f"fixture:{password}")
    with session_factory.begin() as session:
        user = UserModel(email="admin@cinema.com", role="user", full_name="Tên đã chỉnh", password_hash="updated")
        movie = MovieModel(title="Interstellar", description="Mô tả đã chỉnh", duration_minutes=180,
                           release_date=date(2015, 1, 1), poster_url="/static/uploads/custom.jpg")
        session.add_all([user, movie])
        session.flush()
        user_id, movie_id = user.id, movie.id
        # The regular 09:30 Vietnam slot would overlap this existing 09:00 screening.
        showtime = ShowtimeModel(movie_id=movie_id, room_name="ROOM_1", start_time=fixed_now + timedelta(hours=1))
        session.add(showtime)
        session.flush()
        showtime_id = showtime.id

    seed.main()
    with session_factory() as session:
        counts = [session.scalar(select(func.count()).select_from(model))
                  for model in (MovieModel, UserModel, ShowtimeModel, BookingModel)]
        assert all(counts)
    seed.main()
    with session_factory() as session:
        user = session.get(UserModel, user_id)
        assert (user.role, user.full_name, user.password_hash) == ("user", "Tên đã chỉnh", "updated")
        movie = session.get(MovieModel, movie_id)
        assert (movie.description, movie.duration_minutes, movie.release_date, movie.poster_url) == (
            "Mô tả đã chỉnh", 180, date(2015, 1, 1), "/static/uploads/custom.jpg",
        )
        assert list(session.scalars(select(ShowtimeModel.id).where(
            ShowtimeModel.room_name == "ROOM_1",
            ShowtimeModel.start_time >= fixed_now + timedelta(hours=1),
            ShowtimeModel.start_time < fixed_now + timedelta(hours=4),
        ))) == [showtime_id]
        assert counts == [session.scalar(select(func.count()).select_from(model))
                          for model in (MovieModel, UserModel, ShowtimeModel, BookingModel)]
