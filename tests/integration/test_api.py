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
