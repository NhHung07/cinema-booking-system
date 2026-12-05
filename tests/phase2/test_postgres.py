import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import subprocess
import sys
from threading import Barrier, Event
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


def test_concurrent_showtime_creations_serialize_schedule_validation(database, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from fastapi.testclient import TestClient

    from app.core.config import Settings
    from app.core.security import create_access_token
    from app.infrastructure.repositories.sqlalchemy_showtime_repository import SQLAlchemyShowtimeRepository
    from app.main import create_app

    _, _, _, engine, _ = database
    with engine.begin() as conn:
        conn.execute(text("UPDATE users SET role='admin' WHERE id=1"))
    settings = Settings(database_url=engine.url.render_as_string(hide_password=False),
                        jwt_secret_key=uuid.uuid4().hex * 2)
    headers = {"Authorization": "Bearer " + create_access_token(1, settings)}
    schedule_read, allow_commit = Event(), Event()
    original_list = SQLAlchemyShowtimeRepository.list_room_schedule

    def pause_first_after_read(repository, room_name):
        schedule = original_list(repository, room_name)
        if not schedule_read.is_set():
            schedule_read.set()
            assert allow_commit.wait(timeout=10)
        return schedule

    monkeypatch.setattr(SQLAlchemyShowtimeRepository, "list_room_schedule", pause_first_after_read)
    with engine.connect() as conn:
        start = max(datetime.now(UTC), conn.scalar(text("SELECT max(start_time) FROM showtimes"))) + timedelta(days=1)
    with TestClient(create_app(settings)) as client, ThreadPoolExecutor(max_workers=2) as pool:
        def create_showtime(movie_id, when):
            return client.post("/showtimes", headers=headers, json={
                "movie_id": movie_id, "room_name": "ROOM_1", "start_time": when.isoformat(),
            })

        first = pool.submit(create_showtime, 1, start)
        try:
            assert schedule_read.wait(timeout=5)
            second = pool.submit(create_showtime, 2, start + timedelta(minutes=1))
            with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
                deadline = monotonic() + 5
                while monotonic() < deadline:
                    if conn.scalar(text(
                        "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype='advisory' AND NOT granted "
                        "AND database=(SELECT oid FROM pg_database WHERE datname=current_database()))"
                    )):
                        break
                    sleep(.02)
                else:
                    pytest.fail("The competing showtime did not wait for schedule validation")
        finally:
            allow_commit.set()
        assert first.result(timeout=5).status_code == 201
        assert second.result(timeout=5).status_code == 422
    with engine.connect() as conn:
        assert conn.scalar(text(
            "SELECT count(*) FROM showtimes WHERE room_name='ROOM_1' AND start_time>=:start"
        ), {"start": start}) == 1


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


def test_seat_hold_migration_preserves_previous_schema_and_bookings(database, tmp_path):
    _, _, url, engine, _ = database
    before = database_fingerprint(engine)
    env = dict(os.environ, DATABASE_URL=url.replace("postgresql://", "postgresql+psycopg://", 1))
    subprocess.run([sys.executable, "-m", "alembic", "downgrade", "0004_booking_idempotency"],
                   env=env, capture_output=True, check=True)
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT to_regclass('seat_holds')")) is None
        assert conn.scalar(text("SELECT to_regclass('booking_idempotency')")) == "booking_idempotency"
    migrate(url, tmp_path / "hold-upgrade.log")
    assert database_fingerprint(engine) == before
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == "0006_booking_snapshots"


def test_two_workers_arbitrate_hold_direct_booking_and_confirmation(database, tmp_path):
    from app.core.config import Settings
    from app.core.security import create_access_token
    from experiments.phase2.collect import metric_delta

    _, _, url, engine, manifest = database
    settings = Settings(jwt_secret_key=uuid.uuid4().hex * 2)
    showtime, seat = allocation_pair(manifest["available"][0], DatasetSpec(**manifest["spec"]))
    payload = {"showtime_id": showtime, "seat_ids": [seat]}
    headers = [{"Authorization": "Bearer " + create_access_token(i, settings)} for i in range(1, 13)]

    with api_server(url, "D0", tmp_path, settings.jwt_secret_key, namespace="seat_hold_race",
                    redis_url=os.environ.get("PHASE2_REDIS_URL")) as (host, _):
        before = httpx.get(host + "/metrics").text

        def race(path, requests):
            barrier = Barrier(len(requests), timeout=10)

            def send(data):
                endpoint, auth, body = data
                with httpx.Client(timeout=10) as client:
                    barrier.wait()
                    return client.post(host + endpoint, headers=auth, json=body)

            with ThreadPoolExecutor(max_workers=len(requests)) as pool:
                return list(pool.map(send, [(request_path or path, auth, body)
                                            for request_path, auth, body in requests]))

        results = race("/seat-holds", [("", auth, payload) for auth in headers])
        assert sorted(response.status_code for response in results) == [201] + [409] * 11
        winner = next(i for i, response in enumerate(results) if response.status_code == 201)
        hold_id = results[winner].json()["hold_id"]
        owner = headers[winner]
        confirm_path = f"/seat-holds/{hold_id}/confirm"
        responses = race(confirm_path, [("", owner, None)] * 11 + [("/bookings", headers[(winner + 1) % 12], payload)])
        assert sorted(response.status_code for response in responses) == [200] * 10 + [201, 409]
        assert len({response.json()["booking_id"] for response in responses if response.status_code != 409}) == 1
        assert httpx.get(host + f"/seat-holds/{hold_id}", headers=owner).json()["status"] == "CONFIRMED"
        next_showtime, next_seat = allocation_pair(manifest["available"][1], DatasetSpec(**manifest["spec"]))
        next_payload = {"showtime_id": next_showtime, "seat_ids": [next_seat]}
        fresh_race = race("/seat-holds", [("", headers[0], next_payload), ("/bookings", headers[1], next_payload)])
        assert sorted(response.status_code for response in fresh_race) == [201, 409]
        extra_booking = int(fresh_race[1].status_code == 201)

        last_showtime, last_seat = allocation_pair(manifest["available"][2], DatasetSpec(**manifest["spec"]))
        last_owner = headers[2]
        last_hold = httpx.post(host + "/seat-holds", headers=last_owner,
                               json={"showtime_id": last_showtime, "seat_ids": [last_seat]})
        assert last_hold.status_code == 201
        last_path = host + f"/seat-holds/{last_hold.json()['hold_id']}"
        barrier = Barrier(2, timeout=5)

        def race_mutation(method, endpoint):
            barrier.wait()
            return httpx.request(method, endpoint, headers=last_owner, timeout=10)

        with ThreadPoolExecutor(max_workers=2) as pool:
            confirmation = pool.submit(race_mutation, "POST", last_path + "/confirm")
            release = pool.submit(race_mutation, "DELETE", last_path)
            confirm_response, release_response = confirmation.result(), release.result()
        if confirm_response.status_code == 201:
            extra_booking += 1
            assert release_response.status_code == 409
            assert release_response.json()["code"] == "hold_already_confirmed"
        else:
            assert release_response.status_code == 204 and confirm_response.status_code == 409
            assert confirm_response.json()["code"] == "hold_released"
        assert len(metric_delta(before, httpx.get(host + "/metrics").text)["worker_pids"]) == 2
    integrity = verify_bookings(engine, manifest["spec"]["bookings"])
    assert integrity["valid"] and integrity["new_bookings"] == 1 + extra_booking


def test_hold_expires_while_confirm_waits_for_showtime_lock(database, tmp_path):
    from app.core.config import Settings
    from app.core.security import create_access_token

    _, _, url, engine, manifest = database
    settings = Settings(jwt_secret_key=uuid.uuid4().hex * 2)
    showtime, seat = allocation_pair(manifest["available"][0], DatasetSpec(**manifest["spec"]))
    payload = {"showtime_id": showtime, "seat_ids": [seat]}
    auth = {"Authorization": "Bearer " + create_access_token(1, settings)}
    with api_server(url, "C", tmp_path, settings.jwt_secret_key, namespace="seat_hold_expiry") as (host, _):
        created = httpx.post(host + "/seat-holds", headers=auth, json=payload)
        assert created.status_code == 201
        hold_id = created.json()["hold_id"]
        with ThreadPoolExecutor(max_workers=1) as pool:
            with engine.begin() as blocker:
                blocker.execute(text("SELECT id FROM showtimes WHERE id=:id FOR UPDATE"), {"id": showtime})
                # Set the expiry while confirmation is waiting on the showtime lock.
                waiter = pool.submit(httpx.post, host + f"/seat-holds/{hold_id}/confirm", headers=auth, timeout=10)
                with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as observer:
                    deadline = monotonic() + 5
                    while monotonic() < deadline:
                        waiting = observer.scalar(text(
                            "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() "
                            "AND wait_event_type='Lock' AND query LIKE '%FROM showtimes%FOR SHARE%'"))
                        if waiting:
                            break
                        sleep(.02)
                    else:
                        pytest.fail("Confirmation did not wait on the showtime lock")
                blocker.execute(text("UPDATE seat_holds SET expires_at=clock_timestamp() WHERE id=:id"), {"id": hold_id})
            result = waiter.result()
        assert result.status_code == 409 and result.json()["code"] == "hold_expired"
    assert verify_bookings(engine, manifest["spec"]["bookings"])["new_bookings"] == 0


def test_distinct_seats_same_showtime_commit_independently(database):
    from threading import Event

    from sqlalchemy.exc import OperationalError
    from sqlalchemy.orm import Session

    from app.application.services.seat_hold_service import SeatHoldService
    from app.infrastructure.repositories.sqlalchemy_unit_of_work import SQLAlchemyUnitOfWork

    _, _, _, engine, manifest = database
    spec = DatasetSpec(**manifest["spec"])
    showtime, first = allocation_pair(manifest["available"][0], spec)
    second = next(allocation_pair(a, spec)[1] for a in manifest["available"][1:]
                  if allocation_pair(a, spec)[0] == showtime)
    ready, release = Event(), Event()

    def checkout(user_id, seat_id, pause=False):
        with Session(engine) as session:
            uow = SQLAlchemyUnitOfWork(session)
            if pause:
                original_add = uow.seat_holds.add

                def add(hold):
                    original_add(hold)
                    ready.set()
                    assert release.wait(10)

                uow.seat_holds.add = add
            service = SeatHoldService(uow, hold_seconds=300, max_seats=8)
            hold, _ = service.create(user_id, showtime, [seat_id])
            return service.confirm(user_id, hold.hold_id)[0]

    with ThreadPoolExecutor(max_workers=2) as pool:
        first_booking = pool.submit(checkout, 1, first, True)
        try:
            assert ready.wait(5)
            second_booking = pool.submit(checkout, 2, second).result(timeout=3)
            assert second_booking.status == "CONFIRMED"
            assert not first_booking.done()
            with engine.connect() as admin, pytest.raises(OperationalError) as lock_error:
                admin.execute(text("SELECT id FROM showtimes WHERE id=:id FOR UPDATE NOWAIT"), {"id": showtime})
            assert lock_error.value.orig.sqlstate == "55P03"
        finally:
            release.set()
        assert first_booking.result(timeout=5).status == "CONFIRMED"


def test_concurrent_hold_groups_preserve_owner_and_group_invariants(database):
    from sqlalchemy.orm import Session

    from app.application.services.seat_hold_service import SeatHoldService
    from app.core.exceptions import SeatHoldConflictError
    from app.infrastructure.repositories.sqlalchemy_unit_of_work import SQLAlchemyUnitOfWork

    _, _, _, engine, manifest = database
    spec = DatasetSpec(**manifest["spec"])
    showtime, _ = allocation_pair(manifest["available"][0], spec)
    allocations = (allocation_pair(allocation, spec) for allocation in manifest["available"])
    seats = [seat for candidate_showtime, seat in allocations if candidate_showtime == showtime]
    first, common, last, *rest = seats
    barrier = Barrier(2, timeout=5)

    def create(user_id, group):
        with Session(engine) as session:
            service = SeatHoldService(SQLAlchemyUnitOfWork(session), hold_seconds=300, max_seats=8)
            barrier.wait()
            try:
                return service.create(user_id, showtime, group)[0]
            except SeatHoldConflictError as exc:
                return exc

    with ThreadPoolExecutor(max_workers=2) as pool:
        one = pool.submit(create, 1, [first, common])
        two = pool.submit(create, 2, [last, common])
        results = [one.result(timeout=5), two.result(timeout=5)]
        assert sum(isinstance(result, SeatHoldConflictError) for result in results) == 1

        first_owner = pool.submit(create, 3, rest[:2])
        second_owner = pool.submit(create, 3, rest[2:4])
        results = [first_owner.result(timeout=5), second_owner.result(timeout=5)]
        assert sum(isinstance(result, SeatHoldConflictError) for result in results) == 1

    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM seat_holds")) == 2
        assert conn.scalar(text("SELECT count(*) FROM seat_hold_items")) == 4
