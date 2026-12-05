from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from threading import Event

import pytest
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.infrastructure.cache.catalog_cache import RedisCatalogCache
from app.infrastructure.cache.circuit_breaker import CircuitBreaker, CircuitOpenError, CircuitState
from app.infrastructure.database.base import Base
from app.infrastructure.database.models import MovieModel
from app.main import create_app


class FakeClock:
    def __init__(self, now: float = 0.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class CountingRedis:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.data: dict[str, bytes] = {}
        self.get_calls = 0
        self.set_calls = 0
        self.delete_calls = 0

    def get(self, key: str):
        self.get_calls += 1
        if self.fail:
            raise RedisConnectionError("redis down")
        return self.data.get(key)

    def set(self, key: str, value: bytes, ex: int):
        self.set_calls += 1
        if self.fail:
            raise RedisConnectionError("redis down")
        self.data[key] = value

    def delete(self, *keys: str):
        self.delete_calls += 1
        if self.fail:
            raise RedisConnectionError("redis down")
        for key in keys:
            self.data.pop(key, None)

    def scan_iter(self, match: str | None = None):
        if self.fail:
            raise RedisConnectionError("redis down")
        return [key for key in self.data if match is None or key.startswith(match.rstrip("*"))]

    def close(self) -> None:
        pass


def test_circuit_breaker_transitions_closed_open_half_open_and_recovers():
    clock = FakeClock(100.0)
    transitions: list[tuple[CircuitState, CircuitState]] = []
    breaker = CircuitBreaker(
        failure_threshold=2,
        recovery_seconds=10.0,
        clock=clock,
        on_state_change=lambda old, new: transitions.append((old, new)),
    )

    def fail():
        raise RedisConnectionError("redis down")

    with pytest.raises(RedisConnectionError):
        breaker.call(fail)
    assert breaker.state == CircuitState.CLOSED
    assert breaker.call(lambda: "cached") == "cached"
    with pytest.raises(RedisConnectionError):
        breaker.call(fail)
    assert breaker.state == CircuitState.CLOSED

    with pytest.raises(RedisConnectionError):
        breaker.call(fail)
    assert breaker.state == CircuitState.OPEN

    clock.advance(9.9)
    with pytest.raises(CircuitOpenError):
        breaker.call(lambda: None)

    clock.advance(0.1)

    def failed_probe():
        assert breaker.state == CircuitState.HALF_OPEN
        with pytest.raises(CircuitOpenError):
            breaker.call(lambda: None)
        fail()

    with pytest.raises(RedisConnectionError):
        breaker.call(failed_probe)
    assert breaker.state == CircuitState.OPEN
    with pytest.raises(CircuitOpenError):
        breaker.call(lambda: None)

    clock.advance(10.0)
    assert breaker.call(lambda: breaker.state) == CircuitState.HALF_OPEN
    assert breaker.state == CircuitState.CLOSED
    assert transitions == [
        (CircuitState.CLOSED, CircuitState.OPEN),
        (CircuitState.OPEN, CircuitState.HALF_OPEN),
        (CircuitState.HALF_OPEN, CircuitState.OPEN),
        (CircuitState.OPEN, CircuitState.HALF_OPEN),
        (CircuitState.HALF_OPEN, CircuitState.CLOSED),
    ]


@pytest.mark.parametrize("old_call_failed", [False, True])
def test_completion_from_before_open_cannot_decide_probe_outcome(old_call_failed):
    clock = FakeClock()
    breaker = CircuitBreaker(failure_threshold=1, recovery_seconds=10, clock=clock)
    started = Event()
    finish = Event()

    def fail():
        raise RedisConnectionError("redis down")

    def old_call():
        started.set()
        assert finish.wait(3)
        if old_call_failed:
            fail()

    with ThreadPoolExecutor(max_workers=1) as executor:
        pending = executor.submit(breaker.call, old_call)
        try:
            assert started.wait(3)
            with pytest.raises(RedisConnectionError):
                breaker.call(fail)
            clock.advance(10)

            def probe():
                finish.set()
                if old_call_failed:
                    with pytest.raises(RedisConnectionError):
                        pending.result(timeout=3)
                else:
                    pending.result(timeout=3)
                assert breaker.state == CircuitState.HALF_OPEN
                with pytest.raises(CircuitOpenError):
                    breaker.call(lambda: None)

            breaker.call(probe)
            assert breaker.state == CircuitState.CLOSED
        finally:
            finish.set()


def test_redis_catalog_cache_circuit_breaker_short_circuits_and_recovers():
    clock = FakeClock(10.0)
    client = CountingRedis(fail=True)
    breaker = CircuitBreaker(failure_threshold=2, recovery_seconds=5.0, clock=clock)
    cache = RedisCatalogCache(client, namespace="cb", ttl=60, circuit_breaker=breaker)

    # First read fails (1), first write fails (2) -> circuit opens.
    assert cache.get_movies() is None
    cache.put_movies([])
    assert breaker.state == CircuitState.OPEN
    calls_before_open = (client.get_calls, client.set_calls, client.delete_calls)

    # Subsequent calls short-circuit without touching Redis client.
    assert cache.get_movies() is None
    assert cache.get_movie(1) is None
    cache.put_movies([])
    cache.invalidate_movies()
    assert (client.get_calls, client.set_calls, client.delete_calls) == calls_before_open

    # Corrupt payload while closed does NOT open the circuit.
    client.fail = False
    clock.advance(5.0)
    assert cache.get_movies() is None  # Half-open probe succeeds (cache miss) -> closes circuit
    assert breaker.state == CircuitState.CLOSED

    client.data["cinema:catalog:v1:cb:movies:list"] = b"corrupt-json"
    assert cache.get_movies() is None
    assert cache.get_movies() is None
    assert breaker.state == CircuitState.CLOSED


def test_app_falls_back_to_database_immediately_when_cache_circuit_is_open():
    clock = FakeClock(0.0)
    client = CountingRedis(fail=True)
    breaker = CircuitBreaker(failure_threshold=1, recovery_seconds=30.0, clock=clock)
    cache = RedisCatalogCache(client, namespace="appcb", ttl=60, circuit_breaker=breaker)

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        session.add(
            MovieModel(
                id=1,
                title="Interstellar",
                description="Space",
                duration_minutes=169,
                release_date=date(2030, 1, 1),
            )
        )
        session.commit()

    queries: list[str] = []
    event.listen(engine, "before_cursor_execute", lambda *args: queries.append(args[2]))
    app = create_app(
        Settings(database_url="sqlite://", metrics_enabled=True),
        factory,
        catalog_cache=cache,
    )

    try:
        with TestClient(app) as http:
            first = http.get("/movies")
            assert first.status_code == 200
            assert first.json()[0]["title"] == "Interstellar"
            assert breaker.state == CircuitState.OPEN
            reads_after_trip = client.get_calls

            queries.clear()
            second = http.get("/movies")
            assert second.status_code == 200
            assert len(queries) == 1
            assert client.get_calls == reads_after_trip
    finally:
        engine.dispose()


def test_create_app_wires_cache_circuit_breaker_and_emits_metrics(monkeypatch):
    fake_client = CountingRedis(fail=True)
    monkeypatch.setattr("app.main._build_redis_client", lambda _settings: fake_client)

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    settings = Settings(
        database_url="sqlite://",
        catalog_cache_enabled=True,
        cache_circuit_breaker_enabled=True,
        cache_circuit_breaker_failure_threshold=1,
        cache_circuit_breaker_recovery_seconds=30.0,
        metrics_enabled=True,
    )
    app = create_app(settings, factory)
    try:
        with TestClient(app) as client:
            assert app.state.catalog_cache.circuit_breaker is not None
            assert client.get("/movies").status_code == 200
            assert app.state.catalog_cache.circuit_breaker.state == CircuitState.OPEN
            metrics = client.get("/metrics").text
            assert 'cinema_cache_circuit_transitions_total{from_state="closed",to_state="open"}' in metrics
            assert "cinema_cache_circuit_state 2.0" in metrics
    finally:
        engine.dispose()
