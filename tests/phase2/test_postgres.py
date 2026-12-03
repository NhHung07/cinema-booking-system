import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import subprocess
import sys
from threading import Barrier
from time import monotonic, sleep
import uuid

import httpx
import pytest
from redis import Redis
from sqlalchemy import create_engine, text

from experiments.phase2.dataset import DatasetSpec, allocation_pair, build_manifest, seed_database, database_fingerprint, verify_bookings
from experiments.phase2.runtime import DatabaseAdmin
from experiments.phase2.runner import api_server, migrate

pytestmark = pytest.mark.skipif(not os.environ.get("PHASE2_ADMIN_URL"), reason="Requires dedicated PostgreSQL 16 and Redis 7")


@pytest.fixture
def database(tmp_path):
    admin = DatabaseAdmin(os.environ["PHASE2_ADMIN_URL"], uuid.uuid4().hex[:10])
    name = admin.create("test")
    url = admin.database_url(name)
    migrate(url, tmp_path / "migration.log")
    engine = create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))
    manifest = build_manifest(DatasetSpec(users=20, movies=6, rooms=2, seats_per_room=10, showtimes=40, bookings=10))
    seed_database(engine, manifest)
    try:
        yield admin, name, url, engine, manifest
    finally:
        engine.dispose()
        admin.close()


def test_template_restore_preserves_every_table(database):
    admin, name, _, engine, _ = database
    expected = database_fingerprint(engine)
    engine.dispose()
    clone = admin.create("clone", template=name)
    other = create_engine(admin.database_url(clone).replace("postgresql://", "postgresql+psycopg://", 1))
    try:
        assert database_fingerprint(other) == expected
    finally:
        other.dispose()


def test_idempotency_migration_preserves_existing_bookings(database, tmp_path):
    _, _, url, engine, _ = database
    with engine.begin() as conn:
        conn.execute(text("UPDATE users SET role='admin' WHERE id=1"))
        conn.execute(text("UPDATE movies SET poster_url='/static/poster.png' WHERE id=1"))
    before = database_fingerprint(engine)
    env = dict(os.environ, DATABASE_URL=url.replace("postgresql://", "postgresql+psycopg://", 1))
    subprocess.run([sys.executable, "-m", "alembic", "downgrade", "0003_add_movie_poster_url"],
                   env=env, capture_output=True, check=True)
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT to_regclass('booking_idempotency')")) is None
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == "0003_add_movie_poster_url"
        assert conn.scalar(text("SELECT role FROM users WHERE id=1")) == "admin"
        assert conn.scalar(text("SELECT poster_url FROM movies WHERE id=1")) == "/static/poster.png"
    migrate(url, tmp_path / "upgrade.log")
    assert database_fingerprint(engine) == before
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == "0004_booking_idempotency"
        assert conn.scalar(text("SELECT count(*) FROM booking_idempotency")) == 0


def test_keyed_booking_recovers_response_lost_after_commit(database):
    from fastapi.testclient import TestClient
    from app.core.config import Settings
    from app.core.security import create_access_token
    from app.main import create_app

    _, _, _, engine, manifest = database
    settings = Settings(database_url=engine.url.render_as_string(hide_password=False),
                        jwt_secret_key=uuid.uuid4().hex * 2)
    app = create_app(settings)
    headers = {"Authorization": "Bearer " + create_access_token(1, settings), "Idempotency-Key": "lost"}
    showtime, seat = allocation_pair(manifest["available"][0], DatasetSpec(**manifest["spec"]))
    payload = {"showtime_id": showtime, "seat_ids": [seat]}

    async def disconnect_after_commit(scope, receive, send):
        async def drop_reply(message):
            if message["type"] == "http.response.start" and message["status"] == 201:
                raise ConnectionResetError("simulated lost response")
            await send(message)
        await app(scope, receive, drop_reply)

    with TestClient(disconnect_after_commit) as first:
        with pytest.raises(ConnectionResetError, match="simulated lost response"):
            first.post("/bookings", headers=headers, json=payload)
    with engine.connect() as conn:
        booking_id = conn.scalar(text("SELECT booking_id FROM booking_idempotency WHERE user_id=1 AND key='lost'"))
        assert booking_id is not None
    with TestClient(app) as second:
        replay = second.post("/bookings", headers=headers, json=payload)
        assert replay.status_code == 201 and replay.json()["id"] == booking_id
        assert replay.headers["Idempotency-Replayed"] == "true"
    integrity = verify_bookings(engine, manifest["spec"]["bookings"])
    assert integrity["valid"] and integrity["new_bookings"] == 1


@pytest.mark.parametrize("different_payload", [False, True])
def test_keyed_booking_arbitrates_across_workers(database, tmp_path, different_payload):
    from app.core.config import Settings
    from app.core.security import create_access_token
    from experiments.phase2.collect import metric_delta

    _, _, url, engine, manifest = database
    settings = Settings(jwt_secret_key=uuid.uuid4().hex * 2)
    spec = DatasetSpec(**manifest["spec"])
    seats = [allocation_pair(a, spec) for a in manifest["available"][:2]]
    headers = {"Authorization": "Bearer " + create_access_token(1, settings), "Idempotency-Key": "concurrent"}
    barrier = Barrier(12, timeout=10)
    with api_server(url, "D0", tmp_path, settings.jwt_secret_key, namespace="idempotency",
                    redis_url=os.environ.get("PHASE2_REDIS_URL")) as (host, _):
        before = httpx.get(host + "/metrics").text

        def submit(index):
            showtime, seat = seats[index % 2 if different_payload else 0]
            with httpx.Client(timeout=10) as client:
                barrier.wait()
                return client.post(host + "/bookings", headers=headers,
                                   json={"showtime_id": showtime, "seat_ids": [seat]})

        with ThreadPoolExecutor(max_workers=12) as pool:
            with engine.begin() as blocker:
                blocker.execute(text("LOCK TABLE showtimes IN ACCESS EXCLUSIVE MODE"))
                futures = [pool.submit(submit, index) for index in range(12)]
                with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as observer:
                    deadline = monotonic() + 5
                    while monotonic() < deadline:
                        waiting = observer.scalar(text(
                            "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() "
                            "AND wait_event_type='Lock' AND query LIKE 'INSERT INTO booking_idempotency%'"))
                        if waiting:
                            break
                        sleep(.02)
                    else:
                        pytest.fail("A competing request never waited on the uncommitted key")
            responses = [future.result() for future in futures]
        after = httpx.get(host + "/metrics").text
        assert len(metric_delta(before, after)["worker_pids"]) == 2
        successes = [r for r in responses if r.status_code == 201]
        assert len(successes) == (6 if different_payload else 12)
        assert len({r.json()["id"] for r in successes}) == 1
        assert sum("Idempotency-Replayed" not in r.headers for r in successes) == 1
        for conflict in [r for r in responses if r.status_code != 201]:
            assert conflict.status_code == 409 and conflict.json()["code"] == "idempotency_key_conflict"
    integrity = verify_bookings(engine, manifest["spec"]["bookings"])
    assert integrity["valid"] and integrity["new_bookings"] == 1


def test_keyed_multiseat_conflict_rolls_back_key_and_other_seat(database):
    from fastapi.testclient import TestClient
    from app.core.config import Settings
    from app.core.security import create_access_token
    from app.main import create_app

    _, _, _, engine, manifest = database
    settings = Settings(database_url=engine.url.render_as_string(hide_password=False),
                        jwt_secret_key=uuid.uuid4().hex * 2)
    with engine.connect() as conn:
        first, second = conn.execute(text(
            "SELECT s.id FROM seats s WHERE s.room_name='ROOM_1' AND NOT EXISTS "
            "(SELECT 1 FROM booking_seats b WHERE b.showtime_id=1 AND b.seat_id=s.id) ORDER BY s.id LIMIT 2"
        )).scalars().all()
    auth = {"Authorization": "Bearer " + create_access_token(1, settings)}
    with TestClient(create_app(settings)) as client:
        assert client.post("/bookings", headers=auth | {"Idempotency-Key": "winner"},
                           json={"showtime_id": 1, "seat_ids": [second]}).status_code == 201
        headers = auth | {"Idempotency-Key": "rollback"}
        conflict = client.post("/bookings", headers=headers, json={"showtime_id": 1, "seat_ids": [first, second]})
        assert conflict.status_code == 409 and "code" not in conflict.json()
        with engine.connect() as conn:
            assert not conn.scalar(text("SELECT count(*) FROM booking_idempotency WHERE key='rollback'"))
        assert client.post("/bookings", headers=headers,
                           json={"showtime_id": 1, "seat_ids": [first]}).status_code == 201
    integrity = verify_bookings(engine, manifest["spec"]["bookings"])
    assert integrity["valid"] and integrity["new_bookings"] == 2


def test_waiting_claimant_can_book_after_first_transaction_rolls_back(database):
    from sqlalchemy.orm import Session
    from app.application.services.booking_service import BookingService
    from app.infrastructure.repositories.sqlalchemy_unit_of_work import SQLAlchemyUnitOfWork

    _, _, _, engine, manifest = database
    showtime, seat = allocation_pair(manifest["available"][0], DatasetSpec(**manifest["spec"]))

    def place_booking():
        with Session(engine) as session:
            return BookingService(SQLAlchemyUnitOfWork(session)).create_idempotent_booking(
                1, showtime, [seat], "rollback-waiter")

    with ThreadPoolExecutor(max_workers=1) as executor, Session(engine) as first:
        assert SQLAlchemyUnitOfWork(first).booking_idempotency.claim_or_read(
            1, "rollback-waiter", "first-attempt") is None
        waiting = executor.submit(place_booking)
        try:
            with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as observer:
                deadline = monotonic() + 5
                while monotonic() < deadline:
                    if observer.scalar(text(
                        "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() "
                        "AND wait_event_type='Lock' AND query LIKE 'INSERT INTO booking_idempotency%'"
                    )):
                        break
                    sleep(.02)
                else:
                    pytest.fail("The second claim did not wait for the first")
        finally:
            first.rollback()
        body, replayed = waiting.result(timeout=5)
    assert not replayed and body["seat_ids"] == [seat]
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT booking_id FROM booking_idempotency WHERE user_id=1 AND key='rollback-waiter'")) == body["id"]


def test_two_workers_compete_atomically_and_cancellation_releases_seat(database, tmp_path):
    _, _, url, engine, _ = database
    from app.core.security import create_access_token
    from app.core.config import Settings
    secret = uuid.uuid4().hex * 2
    config = Settings(jwt_secret_key=secret)
    headers = [{"Authorization": "Bearer " + create_access_token(i + 1, config)} for i in range(10)]
    # Allocation 0 is not guaranteed free; select an actual free seat in the fixture.
    with engine.connect() as connection:
        seat = connection.scalar(text("SELECT s.id FROM seats s WHERE s.room_name='ROOM_1' AND NOT EXISTS (SELECT 1 FROM booking_seats b WHERE b.showtime_id=1 AND b.seat_id=s.id) LIMIT 1"))
    with api_server(url, "C", tmp_path, secret, namespace="worker_test") as (host, _):
        payload = {"showtime_id": 1, "seat_ids": [seat]}
        with ThreadPoolExecutor(max_workers=10) as pool:
            responses = list(pool.map(lambda h: httpx.post(host + "/bookings", headers=h, json=payload, timeout=10), headers))
        assert sorted(r.status_code for r in responses) == [201] + [409] * 9
        winner = next(i for i, response in enumerate(responses) if response.status_code == 201)
        booking = responses[winner].json()
        assert httpx.get(host + f"/bookings/{booking['id']}", headers=headers[winner]).status_code == 200
        assert httpx.delete(host + f"/bookings/{booking['id']}", headers=headers[winner]).status_code == 200
        assert httpx.post(host + "/bookings", headers=headers[0], json=payload).status_code == 201
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT count(*) FROM bookings b WHERE status='CONFIRMED' AND NOT EXISTS (SELECT 1 FROM booking_seats s WHERE s.booking_id=b.id)")) == 0
            assert connection.scalar(text("SELECT count(*) FROM booking_seats WHERE showtime_id=1 AND seat_id=:seat"), {"seat": seat}) == 1


def test_redis_adapter_real_ttl_corruption_and_namespace_isolation():
    url = os.environ.get("PHASE2_REDIS_URL", "redis://127.0.0.1:36389/0")
    client = Redis.from_url(url)
    namespace = uuid.uuid4().hex
    from app.infrastructure.cache.catalog_cache import RedisCatalogCache
    first = RedisCatalogCache(client, namespace, ttl=1)
    other = RedisCatalogCache(client, namespace + "other")
    try:
        first.put_movies([])
        assert first.get_movies() == []
        assert other.get_movies() is None
        key = f"cinema:catalog:v1:{namespace}:movies:list"
        client.set(key, b"{invalid-json", ex=1)
        assert first.get_movies() is None
        first.put_movies([])
        import time
        deadline = time.monotonic() + 3
        while first.get_movies() is not None and time.monotonic() < deadline:
            time.sleep(.05)
        assert first.get_movies() is None
    finally:
        keys = list(client.scan_iter(f"cinema:catalog:v1:{namespace}*"))
        if keys:
            client.delete(*keys)
        client.close()


def test_two_workers_limit_booking_while_postgres_is_waiting(database, tmp_path):
    _, _, url, engine, manifest = database
    from app.core.config import Settings
    from app.core.security import create_access_token
    from experiments.phase2.collect import metric_delta
    from experiments.phase2.dataset import allocation_pair

    settings = Settings(jwt_secret_key=uuid.uuid4().hex * 2)
    showtime, seat = allocation_pair(manifest["available"][0], DatasetSpec(**manifest["spec"]))
    headers = {"Authorization": "Bearer " + create_access_token(1, settings)}
    with api_server(url, "D2", tmp_path, settings.jwt_secret_key, namespace="worker_limit",
                    redis_url=os.environ.get("PHASE2_REDIS_URL")) as (host, _):
        before = httpx.get(host + "/metrics").text
        with ThreadPoolExecutor(max_workers=24) as pool, engine.begin() as connection:
            connection.execute(text("LOCK TABLE showtimes IN ACCESS EXCLUSIVE MODE"))
            futures = [pool.submit(httpx.post, host + "/bookings", headers=headers,
                                   json={"showtime_id": showtime, "seat_ids": [seat]}, timeout=10)
                       for _ in range(24)]
            first = next(as_completed(futures, timeout=8)).result()
            assert first.status_code == 503 and first.json()["code"] == "booking_overloaded"
            # While the DB transaction blocks admitted requests, the hottest worker is at its cap.
            assert "cinema_booking_in_flight 4.0" in httpx.get(host + "/metrics", timeout=2).text
        responses = [future.result() for future in futures]
        assert sum(r.status_code == 201 for r in responses) == 1
        assert {r.status_code for r in responses} <= {201, 409, 503}
        metrics = metric_delta(before, httpx.get(host + "/metrics").text)
        assert metrics["booking_rejected"] == sum(r.status_code == 503 for r in responses)
        assert len(metrics["booking_admission_by_worker"]) == 2
        assert verify_bookings(engine, manifest["spec"]["bookings"])["valid"]
