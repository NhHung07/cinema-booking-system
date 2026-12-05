import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event

from app.core.config import Settings
from app.core.security import create_access_token
from app.main import create_app


def _register_and_login(client: TestClient, email: str) -> dict[str, str]:
    response = client.post(
        "/auth/register",
        json={"email": email, "password": "password123", "full_name": "Test User"},
    )
    assert response.status_code == 201, response.text
    response = client.post("/auth/login", json={"email": email, "password": "password123"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_register_login_and_catalog(client: TestClient, catalog: dict[str, int]) -> None:
    headers = _register_and_login(client, "first@example.com")

    movies = client.get("/movies")
    assert movies.status_code == 200
    assert movies.json()[0]["id"] == catalog["movie_id"]

    showtimes = client.get("/showtimes", params={"movie_id": catalog["movie_id"]})
    assert showtimes.status_code == 200
    assert showtimes.json()[0]["id"] == catalog["showtime_id"]

    assert client.post("/bookings", json={"showtime_id": catalog["showtime_id"], "seat_ids": [catalog["seat_1"]]}).status_code == 401
    assert headers["Authorization"].startswith("Bearer ")


def test_booking_conflict_and_cancellation_releases_seat(client: TestClient, catalog: dict[str, int]) -> None:
    first_headers = _register_and_login(client, "first@example.com")
    second_headers = _register_and_login(client, "second@example.com")
    request_body = {"showtime_id": catalog["showtime_id"], "seat_ids": [catalog["seat_1"], catalog["seat_2"]]}

    created = client.post("/bookings", json=request_body, headers=first_headers)
    assert created.status_code == 201, created.text
    booking_id = created.json()["id"]

    conflict = client.post("/bookings", json=request_body, headers=second_headers)
    assert conflict.status_code == 409

    seats = client.get(f"/showtimes/{catalog['showtime_id']}/seats")
    assert seats.status_code == 200
    assert {seat["available"] for seat in seats.json()["seats"][:2]} == {False}

    mine = client.get("/bookings/me", headers=first_headers)
    assert mine.status_code == 200
    assert mine.json()[0]["id"] == booking_id

    cancelled = client.delete(f"/bookings/{booking_id}", headers=first_headers)
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "CANCELLED"

    replacement = client.post("/bookings", json=request_body, headers=second_headers)
    assert replacement.status_code == 201, replacement.text


def test_cors_allows_the_vite_development_origin(client: TestClient) -> None:
    response = client.options(
        "/bookings",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"


def test_booking_key_replays_snapshot_and_rejects_different_payload(client, catalog):
    headers = _register_and_login(client, "keyed@example.com") | {"Idempotency-Key": "first-booking"}
    payload = {"showtime_id": catalog["showtime_id"], "seat_ids": [catalog["seat_2"], catalog["seat_1"]]}
    first = client.post("/bookings", json=payload, headers=headers)
    assert first.status_code == 201
    replay = client.post("/bookings", json=dict(payload, seat_ids=payload["seat_ids"][::-1]), headers=headers)
    assert replay.status_code == 201 and replay.json() == first.json()
    assert replay.headers["Idempotency-Replayed"] == "true"
    conflict = client.post("/bookings", json=dict(payload, seat_ids=[catalog["seat_1"]]), headers=headers)
    assert conflict.status_code == 409 and conflict.json()["code"] == "idempotency_key_conflict"
    booking_id = first.json()["id"]
    assert client.delete(f"/bookings/{booking_id}", headers=headers).status_code == 200
    replay = client.post("/bookings", json=payload, headers=headers)
    assert replay.json() == first.json()
    assert client.get(f"/bookings/{booking_id}", headers=headers).json()["status"] == "CANCELLED"


def test_expired_showtime_rejects_new_booking_but_replays_old_key(client, catalog, session_factory):
    from datetime import UTC, datetime, timedelta
    from app.infrastructure.database.models import ShowtimeModel

    auth = _register_and_login(client, "key-expired@example.com")
    headers = auth | {"Idempotency-Key": "before-start"}
    payload = {"showtime_id": catalog["showtime_id"], "seat_ids": [catalog["seat_1"]]}
    created = client.post("/bookings", json=payload, headers=headers)
    assert created.status_code == 201
    with session_factory() as session:
        showtime = session.get(ShowtimeModel, catalog["showtime_id"])
        showtime.start_time = datetime.now(UTC) - timedelta(hours=1)
        session.commit()
    replay = client.post("/bookings", json=payload, headers=headers)
    assert replay.status_code == 201 and replay.json() == created.json()
    assert replay.headers["Idempotency-Replayed"] == "true"
    new_payload = dict(payload, seat_ids=[catalog["seat_2"]])
    for incoming in [auth, auth | {"Idempotency-Key": "after-start"}]:
        assert client.post("/bookings", json=new_payload, headers=incoming).status_code == 422


def test_booking_key_validation_and_failed_booking_releases_key(client, catalog):
    auth = _register_and_login(client, "rollback@example.com")
    payload = {"showtime_id": catalog["showtime_id"], "seat_ids": [catalog["seat_1"]]}
    for keys in [[""], ["a,b"], ["a" * 129], ["a", "b"]]:
        headers = list(auth.items()) + [("Idempotency-Key", key) for key in keys]
        response = client.post("/bookings", json=payload, headers=headers)
        assert response.status_code == 400 and response.json()["code"] == "invalid_idempotency_key"
    headers = auth | {"Idempotency-Key": "reusable"}
    assert client.post("/bookings", json=dict(payload, seat_ids=[catalog["seat_other_room"]]), headers=headers).status_code == 422
    assert client.post("/bookings", json=payload, headers=headers).status_code == 201


def test_booking_key_is_scoped_to_authenticated_user(client, catalog):
    first = _register_and_login(client, "first-key@example.com") | {"Idempotency-Key": "same-key"}
    second = _register_and_login(client, "second-key@example.com") | {"Idempotency-Key": "same-key"}
    payload = {"showtime_id": catalog["showtime_id"], "seat_ids": [catalog["seat_1"]]}
    created = client.post("/bookings", json=payload, headers=first)
    assert created.status_code == 201
    assert client.post("/bookings", json=payload, headers={"Idempotency-Key": "same-key"}).status_code == 401
    conflict = client.post("/bookings", json=payload, headers=second)
    assert conflict.status_code == 409 and "code" not in conflict.json()
    other = client.post("/bookings", json=dict(payload, seat_ids=[catalog["seat_2"]]), headers=second)
    assert other.status_code == 201 and other.json()["id"] != created.json()["id"]


def test_split_booking_auth_returns_connection_before_booking(session_factory, catalog):
    settings = Settings(jwt_secret_key="test-secret-key-with-at-least-thirty-two-bytes",
                        booking_split_auth=True)
    pool = session_factory.kw["bind"].pool
    calls = []
    event.listen(pool, "checkout", lambda *args: calls.append("checkout"))
    event.listen(pool, "checkin", lambda *args: calls.append("checkin"))
    with TestClient(create_app(settings=settings, session_factory=session_factory)) as client:
        headers = _register_and_login(client, "split@example.com")
        payload = {"showtime_id": catalog["showtime_id"], "seat_ids": [catalog["seat_1"]]}
        calls.clear()
        assert client.post("/bookings", json=payload).status_code == 401
        assert calls == []
        absent = {"Authorization": "Bearer " + create_access_token(999, settings)}
        assert client.post("/bookings", json=payload, headers=absent).status_code == 401
        assert calls == ["checkout", "checkin"]
        calls.clear()
        created = client.post("/bookings", json=payload, headers=headers)
        assert created.status_code == 201
        assert calls == ["checkout", "checkin", "checkout", "checkin"]
        assert client.post("/bookings", json=payload, headers=headers).status_code == 409
        assert client.delete(f"/bookings/{created.json()['id']}", headers=headers).status_code == 200


def test_admin_create_movie_permissions(client: TestClient, session_factory) -> None:
    movie_payload = {
        "title": "Gladiator II",
        "description": "Epic historical action film",
        "duration_minutes": 148,
        "release_date": "2024-11-22",
    }
    # 1. Unauthenticated -> 401
    unauth = client.post("/movies", json=movie_payload)
    assert unauth.status_code == 401

    # 2. Regular user -> 403
    user_headers = _register_and_login(client, "regular_user@example.com")
    forbidden = client.post("/movies", json=movie_payload, headers=user_headers)
    assert forbidden.status_code == 403

    # 3. Admin user -> 201
    from app.core.security import hash_password
    from app.infrastructure.database.models import UserModel

    with session_factory() as session:
        admin_model = UserModel(
            email="admin@example.com",
            password_hash=hash_password("adminpass123"),
            full_name="Admin User",
            role="admin",
        )
        session.add(admin_model)
        session.commit()

    login_resp = client.post("/auth/login", json={"email": "admin@example.com", "password": "adminpass123"})
    assert login_resp.status_code == 200
    assert login_resp.json()["role"] == "admin"
    admin_headers = {"Authorization": f"Bearer {login_resp.json()['access_token']}"}

    me_resp = client.get("/auth/me", headers=admin_headers)
    assert me_resp.status_code == 200
    assert me_resp.json()["role"] == "admin"

    created = client.post("/movies", json=movie_payload, headers=admin_headers)
    assert created.status_code == 201, created.text
    created_data = created.json()
    assert created_data["title"] == "Gladiator II"
    assert created_data["duration_minutes"] == 148

    all_movies = client.get("/movies")
    assert any(m["id"] == created_data["id"] for m in all_movies.json())


@pytest.mark.parametrize("split_auth", [False, True])
@pytest.mark.parametrize("keyed", [False, True])
def test_admin_cannot_book_tickets(catalog: dict[str, int], session_factory, split_auth: bool, keyed: bool) -> None:
    from app.core.security import hash_password
    from app.infrastructure.database.models import UserModel

    with session_factory() as session:
        admin = UserModel(
            email="admin_booking@example.com",
            password_hash=hash_password("adminpass123"),
            full_name="Admin Booking Test",
            role="admin",
        )
        session.add(admin)
        session.commit()

    settings = Settings(jwt_secret_key="test-secret-key-with-at-least-thirty-two-bytes",
                        booking_split_auth=split_auth)
    with TestClient(create_app(settings=settings, session_factory=session_factory)) as client:
        login_resp = client.post(
            "/auth/login",
            json={"email": "admin_booking@example.com", "password": "adminpass123"},
        )
        assert login_resp.status_code == 200
        admin_headers = {"Authorization": f"Bearer {login_resp.json()['access_token']}"}

        if keyed:
            admin_headers["Idempotency-Key"] = "admin-booking"

        # Admin attempts to book a seat -> 403 Forbidden
        booking_resp = client.post(
            "/bookings",
            json={"showtime_id": catalog["showtime_id"], "seat_ids": [catalog["seat_1"]]},
            headers=admin_headers,
        )
        assert booking_resp.status_code == 403
        assert "quản trị viên" in booking_resp.json()["detail"].lower() or "admin" in booking_resp.json()["detail"].lower()


def test_admin_image_upload_and_movie_creation(client: TestClient, session_factory) -> None:
    import base64
    from app.core.security import hash_password
    from app.infrastructure.database.models import UserModel

    with session_factory() as session:
        admin = UserModel(
            email="admin_upload@example.com",
            password_hash=hash_password("adminpass123"),
            full_name="Admin Upload",
            role="admin",
        )
        session.add(admin)
        session.commit()

    login_resp = client.post(
        "/auth/login",
        json={"email": "admin_upload@example.com", "password": "adminpass123"},
    )
    admin_headers = {"Authorization": f"Bearer {login_resp.json()['access_token']}"}

    # 1. Test image upload
    fake_png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4"
    b64_str = f"data:image/png;base64,{base64.b64encode(fake_png_bytes).decode()}"
    upload_resp = client.post(
        "/movies/upload-image",
        json={"filename": "poster.png", "image_data": b64_str},
        headers=admin_headers,
    )
    assert upload_resp.status_code == 200
    image_url = upload_resp.json()["image_url"]
    assert image_url.startswith("/static/uploads/")

    try:
        # 2. Test movie creation with poster_url
        movie_payload = {
            "title": "Moana 2",
            "description": "Animated adventure",
            "duration_minutes": 100,
            "release_date": "2024-11-27",
            "poster_url": image_url,
        }
        create_resp = client.post("/movies", json=movie_payload, headers=admin_headers)
        assert create_resp.status_code == 201
        assert create_resp.json()["poster_url"] == image_url
    finally:
        from pathlib import Path
        Path(image_url.lstrip("/")).unlink(missing_ok=True)


def test_admin_create_showtime(client: TestClient, catalog: dict[str, int], session_factory) -> None:
    from app.core.security import hash_password
    from app.infrastructure.database.models import UserModel

    with session_factory() as session:
        admin = UserModel(
            email="admin_showtime@example.com",
            password_hash=hash_password("adminpass123"),
            full_name="Admin Showtime",
            role="admin",
        )
        session.add(admin)
        session.commit()

    login_resp = client.post(
        "/auth/login",
        json={"email": "admin_showtime@example.com", "password": "adminpass123"},
    )
    admin_headers = {"Authorization": f"Bearer {login_resp.json()['access_token']}"}

    user_headers = _register_and_login(client, "regular_showtime@example.com")

    from datetime import UTC, datetime, timedelta
    future_start = (datetime.now(UTC) + timedelta(days=2)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    showtime_payload = {
        "movie_id": catalog["movie_id"],
        "room_name": "ROOM_1",
        "start_time": future_start,
    }

    # 1. Non-admin cannot create showtime
    forbidden = client.post("/showtimes", json=showtime_payload, headers=user_headers)
    assert forbidden.status_code == 403

    # 2. Admin can create showtime
    created = client.post("/showtimes", json=showtime_payload, headers=admin_headers)
    assert created.status_code == 201
    assert created.json()["room_name"] == "ROOM_1"
    assert created.json()["movie_id"] == catalog["movie_id"]


def test_admin_update_and_delete_movie(client: TestClient, session_factory) -> None:
    from app.core.security import hash_password
    from app.infrastructure.database.models import UserModel

    with session_factory() as session:
        admin = UserModel(
            email="admin_crud_movie@example.com",
            password_hash=hash_password("adminpass123"),
            full_name="Admin Movie CRUD",
            role="admin",
        )
        session.add(admin)
        session.commit()

    login_resp = client.post(
        "/auth/login",
        json={"email": "admin_crud_movie@example.com", "password": "adminpass123"},
    )
    admin_headers = {"Authorization": f"Bearer {login_resp.json()['access_token']}"}

    # 1. Create a movie
    create_resp = client.post(
        "/movies",
        json={
            "title": "Old Movie Title",
            "description": "Old description",
            "duration_minutes": 100,
            "release_date": "2026-01-01",
        },
        headers=admin_headers,
    )
    assert create_resp.status_code == 201
    movie_id = create_resp.json()["id"]

    # 2. Update movie
    update_resp = client.put(
        f"/movies/{movie_id}",
        json={
            "title": "New Movie Title",
            "description": "New updated description",
            "duration_minutes": 135,
            "release_date": "2026-05-20",
            "poster_url": "https://example.com/poster.jpg",
        },
        headers=admin_headers,
    )
    assert update_resp.status_code == 200
    assert update_resp.json()["title"] == "New Movie Title"
    assert update_resp.json()["duration_minutes"] == 135
    assert update_resp.json()["poster_url"] == "https://example.com/poster.jpg"

    # 3. Non-admin cannot delete
    user_headers = _register_and_login(client, "regular_delete@example.com")
    forbidden = client.delete(f"/movies/{movie_id}", headers=user_headers)
    assert forbidden.status_code == 403

    # 4. Admin deletes movie
    del_resp = client.delete(f"/movies/{movie_id}", headers=admin_headers)
    assert del_resp.status_code == 200
    assert client.get(f"/movies/{movie_id}").status_code == 404


def test_admin_update_and_delete_showtime(client: TestClient, catalog: dict[str, int], session_factory) -> None:
    from app.core.security import hash_password
    from app.infrastructure.database.models import UserModel

    with session_factory() as session:
        admin = UserModel(
            email="admin_crud_st@example.com",
            password_hash=hash_password("adminpass123"),
            full_name="Admin Showtime CRUD",
            role="admin",
        )
        session.add(admin)
        session.commit()

    login_resp = client.post(
        "/auth/login",
        json={"email": "admin_crud_st@example.com", "password": "adminpass123"},
    )
    admin_headers = {"Authorization": f"Bearer {login_resp.json()['access_token']}"}

    from datetime import UTC, datetime, timedelta
    start_1 = (datetime.now(UTC) + timedelta(days=2)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    start_2 = (datetime.now(UTC) + timedelta(days=2, hours=5)).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    # 1. Create a showtime
    create_resp = client.post(
        "/showtimes",
        json={
            "movie_id": catalog["movie_id"],
            "room_name": "ROOM_1",
            "start_time": start_1,
        },
        headers=admin_headers,
    )
    assert create_resp.status_code == 201
    st_id = create_resp.json()["id"]

    # 2. Get single showtime
    get_resp = client.get(f"/showtimes/{st_id}")
    assert get_resp.status_code == 200
    assert get_resp.json()["id"] == st_id
    assert get_resp.json()["room_name"] == "ROOM_1"

    # 3. Update showtime
    update_resp = client.put(
        f"/showtimes/{st_id}",
        json={
            "room_name": "ROOM_2",
            "start_time": start_2,
        },
        headers=admin_headers,
    )
    assert update_resp.status_code == 200
    assert update_resp.json()["room_name"] == "ROOM_2"

    # 4. Delete showtime
    del_resp = client.delete(f"/showtimes/{st_id}", headers=admin_headers)
    assert del_resp.status_code == 200
    assert client.get(f"/showtimes/{st_id}").status_code == 404


def test_rooms_pricing_enriched_bookings_schedule_overlap_and_cancel_guards(
    client: TestClient, catalog: dict[str, int], session_factory
) -> None:
    from datetime import UTC, datetime, timedelta
    from app.core.security import hash_password
    from app.infrastructure.database.models import SeatModel, ShowtimeModel, UserModel

    with session_factory() as session:
        session.add(SeatModel(room_name="ROOM_1", row="B", number=2))
        admin = UserModel(
            email="admin_rules@example.com",
            password_hash=hash_password("adminpass123"),
            full_name="Admin Rules",
            role="admin",
        )
        session.add(admin)
        session.commit()

    # 1. GET /rooms and seat pricing metadata
    rooms_resp = client.get("/rooms")
    assert rooms_resp.status_code == 200
    rooms = {r["room_name"]: r for r in rooms_resp.json()}
    assert rooms["ROOM_1"]["total_seats"] == 3
    assert rooms["ROOM_2"]["room_type"] == "VIP"

    seats_resp = client.get(f"/showtimes/{catalog['showtime_id']}/seats")
    assert seats_resp.status_code == 200
    by_label = {s["seat_number"]: s for s in seats_resp.json()["seats"]}
    assert by_label["A1"]["seat_type"] == "STANDARD" and by_label["A1"]["price"] == 90_000
    assert by_label["B2"]["seat_type"] == "VIP" and by_label["B2"]["price"] == 110_000

    # 2. Enriched /bookings/me preserves snapshot after cancellation and blocks delete on 422 (not 500)
    user_headers = _register_and_login(client, "enriched_user@example.com")
    booked = client.post(
        "/bookings",
        json={"showtime_id": catalog["showtime_id"], "seat_ids": [catalog["seat_1"]]},
        headers=user_headers,
    )
    assert booked.status_code == 201
    booking_id = booked.json()["id"]

    mine = client.get("/bookings/me", headers=user_headers)
    assert mine.status_code == 200
    assert mine.json()[0]["movie_title"] == "Interstellar"
    assert mine.json()[0]["seat_labels"] == ["A1"]
    assert mine.json()[0]["total_amount"] == 90_000

    assert client.delete(f"/bookings/{booking_id}", headers=user_headers).status_code == 200
    mine_after_cancel = client.get("/bookings/me", headers=user_headers).json()[0]
    assert mine_after_cancel["status"] == "CANCELLED"
    assert mine_after_cancel["seat_labels"] == ["A1"]
    assert mine_after_cancel["total_amount"] == 90_000

    admin_login = client.post("/auth/login", json={"email": "admin_rules@example.com", "password": "adminpass123"})
    admin_headers = {"Authorization": f"Bearer {admin_login.json()['access_token']}"}
    assert client.delete(f"/showtimes/{catalog['showtime_id']}", headers=admin_headers).status_code == 422
    assert client.delete(f"/movies/{catalog['movie_id']}", headers=admin_headers).status_code == 422

    # 3. Past and overlapping showtime rejection + 1500-char poster_url support
    long_url = "https://example.com/" + ("a" * 1400) + ".jpg"
    movie_resp = client.post(
        "/movies",
        json={
            "title": "Long Poster Movie",
            "description": "Test",
            "duration_minutes": 120,
            "release_date": "2026-12-10",
            "poster_url": long_url,
        },
        headers=admin_headers,
    )
    assert movie_resp.status_code == 201
    assert movie_resp.json()["poster_url"] == long_url

    past_time = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    assert client.post(
        "/showtimes",
        json={"movie_id": catalog["movie_id"], "room_name": "ROOM_1", "start_time": past_time},
        headers=admin_headers,
    ).status_code == 422

    # Showtime in catalog starts at now + 2h and Interstellar lasts 169 min -> +3h overlaps in ROOM_1
    overlap_time = (datetime.now(UTC) + timedelta(hours=3)).isoformat()
    assert client.post(
        "/showtimes",
        json={"movie_id": movie_resp.json()["id"], "room_name": "ROOM_1", "start_time": overlap_time},
        headers=admin_headers,
    ).status_code == 422

    # 4. Cannot cancel booking after showtime started
    future_st = client.post(
        "/showtimes",
        json={
            "movie_id": movie_resp.json()["id"],
            "room_name": "ROOM_2",
            "start_time": (datetime.now(UTC) + timedelta(hours=2)).isoformat(),
        },
        headers=admin_headers,
    )
    assert future_st.status_code == 201
    st2_id = future_st.json()["id"]
    b2 = client.post(
        "/bookings",
        json={"showtime_id": st2_id, "seat_ids": [catalog["seat_other_room"]]},
        headers=user_headers,
    )
    assert b2.status_code == 201
    original_showtime = client.get(f"/showtimes/{st2_id}").json()
    move = client.put(
        f"/showtimes/{st2_id}",
        json={"room_name": "ROOM_2", "start_time": (datetime.now(UTC) + timedelta(days=1)).isoformat()},
        headers=admin_headers,
    )
    assert move.status_code == 422
    assert "Không thể đổi giờ" in move.json()["detail"]
    assert client.get(f"/showtimes/{st2_id}").json() == original_showtime
    with session_factory() as session:
        st_model = session.get(ShowtimeModel, st2_id)
        st_model.start_time = datetime.now(UTC) - timedelta(minutes=5)
        session.commit()
    assert client.delete(f"/bookings/{b2.json()['id']}", headers=user_headers).status_code == 422


def test_openapi_and_redirects_preserve_the_gateway_prefix(client: TestClient) -> None:
    gateway_docs = client.get("/api/docs")
    assert gateway_docs.status_code == 200
    assert "url: '/api/openapi.json'" in gateway_docs.text
    schema = client.get("/api/openapi.json")
    assert schema.status_code == 200
    assert {"url": "/api"} in schema.json()["servers"]
    assert "/movies" in schema.json()["paths"]

    direct_docs = client.get("/docs")
    assert direct_docs.status_code == 200
    assert "url: '/openapi.json'" in direct_docs.text
    assert client.get("/openapi.json").status_code == 200

    redirect = client.get("/api/movies/", follow_redirects=False)
    assert redirect.status_code == 307
    assert redirect.headers["Location"].endswith("/api/movies")
