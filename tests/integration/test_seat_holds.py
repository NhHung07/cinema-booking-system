from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app.core.config import Settings
from app.core.security import create_access_token
from app.infrastructure.database.models import SeatHoldModel, UserModel
from app.main import create_app


def hold_headers(session_factory, email, role="user"):
    with session_factory() as session:
        user = UserModel(email=email, full_name=email, password_hash="unused", role=role)
        session.add(user)
        session.commit()
        user_id = session.scalar(select(UserModel.id).where(UserModel.email == email))
    config = Settings(jwt_secret_key="test-secret-key-with-at-least-thirty-two-bytes")
    return {"Authorization": f"Bearer {create_access_token(user_id, config)}"}


def test_seat_map_reports_the_configured_hold_limit(client, catalog, session_factory, monkeypatch):
    monkeypatch.setattr(client.app.state.settings, "seat_hold_max_seats", 1)
    showtime_id = catalog["showtime_id"]
    availability = client.get(f"/showtimes/{showtime_id}/seats").json()
    assert availability["seat_hold_max_seats"] == 1

    headers = hold_headers(session_factory, "limited-hold@example.test")
    payload = {"showtime_id": showtime_id, "seat_ids": [catalog["seat_1"], catalog["seat_2"]]}
    assert client.post("/seat-holds", headers=headers, json=payload).status_code == 422
    assert client.post("/seat-holds", headers=headers, json=payload | {"seat_ids": [catalog["seat_1"]]}).status_code == 201


def test_hold_prevents_direct_booking_and_replays_confirmation(client, catalog, session_factory):
    first = hold_headers(session_factory, "holder@example.test")
    second = hold_headers(session_factory, "other@example.test")
    payload = {"showtime_id": catalog["showtime_id"], "seat_ids": [catalog["seat_1"]]}
    result = client.post("/seat-holds", json=payload, headers=first)
    assert result.status_code == 201
    hold = result.json()
    url = f"/seat-holds/{hold['hold_id']}"
    assert client.post("/seat-holds", json=payload, headers=first).json() == hold
    assert client.get("/seat-holds/active", params={"showtime_id": payload["showtime_id"]}, headers=first).json() == hold
    assert client.get(url, headers=second).status_code == 404
    assert client.post("/bookings", json=payload, headers=second).status_code == 409
    assert client.post("/bookings", json=payload, headers=second | {"Idempotency-Key": "other"}).status_code == 409
    seats = client.get(f"/showtimes/{payload['showtime_id']}/seats").json()["seats"]
    assert any(s["seat_id"] == catalog["seat_1"] and s["status"] == "HELD" and not s["available"] for s in seats)
    created = client.post(url + "/confirm", headers=first)
    assert created.status_code == 201
    with session_factory() as session:
        session.execute(update(SeatHoldModel).where(SeatHoldModel.booking_id == created.json()["booking_id"])
                        .values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
        session.commit()
    replayed = client.post(url + "/confirm", headers=first)
    assert replayed.status_code == 200
    assert replayed.json()["status"] == "CONFIRMED" and replayed.json()["booking_id"] == created.json()["booking_id"]
    assert client.get(url, headers=first).json()["booking_id"] == created.json()["booking_id"]
    assert len(client.get("/bookings/me", headers=first).json()) == 1


def test_hold_expiry_and_multi_seat_conflict_leave_other_seat_available(client, catalog, session_factory):
    first = hold_headers(session_factory, "first-hold@example.test")
    second = hold_headers(session_factory, "second-hold@example.test")
    showtime = catalog["showtime_id"]
    seat1, seat2 = catalog["seat_1"], catalog["seat_2"]
    existing = client.post("/seat-holds", headers=first,
                           json={"showtime_id": showtime, "seat_ids": [seat1]}).json()
    conflict = client.post("/seat-holds", headers=second, json={"showtime_id": showtime, "seat_ids": [seat1, seat2]})
    assert conflict.status_code == 409 and conflict.json()["code"] == "seats_unavailable"
    availability = client.get(f"/showtimes/{showtime}/seats").json()["seats"]
    assert next(s for s in availability if s["seat_id"] == seat2)["available"]
    with session_factory() as session:
        session.execute(update(SeatHoldModel).where(SeatHoldModel.user_id == select(UserModel.id).where(
            UserModel.email == "first-hold@example.test").scalar_subquery())
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
        session.commit()
    url = f"/seat-holds/{existing['hold_id']}"
    assert client.get(url, headers=first).json()["status"] == "EXPIRED"
    assert client.post(url + "/confirm", headers=first).json()["code"] == "hold_expired"
    assert client.post("/seat-holds", headers=second,
                       json={"showtime_id": showtime, "seat_ids": [seat1, seat2]}).status_code == 201


def test_active_hold_blocks_admin_changes_but_released_hold_does_not(client, catalog, session_factory):
    buyer = hold_headers(session_factory, "buyer@example.test")
    admin = hold_headers(session_factory, "admin-hold@example.test", role="admin")
    showtime = catalog["showtime_id"]
    payload = {"showtime_id": showtime, "seat_ids": [catalog["seat_1"]]}
    assert client.post("/seat-holds", headers=admin, json=payload).status_code == 403
    active = client.post("/seat-holds", headers=buyer, json=payload).json()
    other = client.post("/seat-holds", headers=buyer, json=dict(payload, seat_ids=[catalog["seat_2"]]))
    assert other.status_code == 409 and other.json()["code"] == "active_hold_exists"
    edit = {"room_name": "ROOM_2", "start_time": (datetime.now(UTC) + timedelta(hours=3)).isoformat()}
    assert client.put(f"/showtimes/{showtime}", headers=admin, json=edit).json()["code"] == "showtime_has_active_holds"
    assert client.delete(f"/showtimes/{showtime}", headers=admin).status_code == 409
    assert client.delete(f"/movies/{catalog['movie_id']}", headers=admin).status_code == 409
    url = f"/seat-holds/{active['hold_id']}"
    assert client.delete(url, headers=buyer).status_code == 204
    assert client.delete(url, headers=buyer).status_code == 204
    assert client.post(url + "/confirm", headers=buyer).json()["code"] == "hold_released"
    assert client.put(f"/showtimes/{showtime}", headers=admin, json=edit).status_code == 200


def test_lost_create_and_confirm_responses_can_be_recovered(catalog, session_factory):
    headers = hold_headers(session_factory, "lost-hold@example.test")
    settings = Settings(jwt_secret_key="test-secret-key-with-at-least-thirty-two-bytes")
    app = create_app(settings, session_factory=session_factory)

    async def drop_created_response(scope, receive, send):
        async def drop(message):
            if message["type"] == "http.response.start" and message["status"] == 201:
                raise ConnectionResetError("simulated disconnect after commit")
            await send(message)
        await app(scope, receive, drop)

    showtime = catalog["showtime_id"]
    payload = {"showtime_id": showtime, "seat_ids": [catalog["seat_1"]]}
    with TestClient(drop_created_response) as disconnected, TestClient(app) as recovered:
        with pytest.raises(ConnectionResetError, match="simulated disconnect after commit"):
            disconnected.post("/seat-holds", headers=headers, json=payload)
        result = recovered.get("/seat-holds/active", params={"showtime_id": showtime}, headers=headers)
        assert result.status_code == 200 and result.json()["status"] == "ACTIVE"
        url = f"/seat-holds/{result.json()['hold_id']}"
        with pytest.raises(ConnectionResetError, match="simulated disconnect after commit"):
            disconnected.post(url + "/confirm", headers=headers)
        state = recovered.get(url, headers=headers).json()
        assert state["status"] == "CONFIRMED" and state["booking_id"] is not None
        repeated = recovered.post(url + "/confirm", headers=headers)
        assert repeated.status_code == 200 and repeated.json() == state
        assert len(recovered.get("/bookings/me", headers=headers).json()) == 1
