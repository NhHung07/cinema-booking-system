from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app.api.rate_limit import InMemoryRateLimiter, RateLimitRule, RedisRateLimiter
from app.core.config import Settings
from app.core.security import create_access_token
from app.infrastructure.cache.circuit_breaker import CircuitBreaker, CircuitState
from app.infrastructure.database.base import Base
from app.infrastructure.database.models import MovieModel
from app.main import create_app


class FakeWallClock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeScriptRedis:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[tuple[list[str], list[object]]] = []
        self.response = [1, 4, 60000]

    def register_script(self, script: str):
        assert "ZREMRANGEBYSCORE" in script

        def run(*, keys, args):
            self.calls.append((list(keys), list(args)))
            if self.fail:
                raise RedisConnectionError("redis unreachable")
            return self.response

        return run

    def close(self) -> None:
        pass


def test_in_memory_rate_limiter_enforces_sliding_window():
    clock = FakeWallClock(1000.0)
    limiter = InMemoryRateLimiter(clock=clock)
    rule = RateLimitRule("auth", limit=2, window_seconds=10)

    first = limiter.check(rule, "ip:1.2.3.4")
    assert first.allowed is True
    assert first.remaining == 1

    clock.advance(4.0)
    second = limiter.check(rule, "ip:1.2.3.4")
    assert second.allowed is True
    assert second.remaining == 0

    blocked = limiter.check(rule, "ip:1.2.3.4")
    assert blocked.allowed is False
    assert blocked.remaining == 0
    assert blocked.retry_after_seconds == 6

    # After 6 seconds the oldest entry (t=1000) expires while t=1004 remains.
    clock.advance(6.1)
    recovered = limiter.check(rule, "ip:1.2.3.4")
    assert recovered.allowed is True
    assert recovered.remaining == 0


def test_redis_rate_limiter_parses_script_and_fails_open_with_circuit_breaker():
    clock = FakeWallClock(500.0)
    redis_client = FakeScriptRedis()
    breaker = CircuitBreaker(failure_threshold=1, recovery_seconds=30.0, clock=clock)
    limiter = RedisRateLimiter(redis_client, namespace="test", clock=clock, circuit_breaker=breaker)
    rule = RateLimitRule("booking", limit=5, window_seconds=60)

    allowed = limiter.check(rule, "user:7")
    assert allowed.allowed is True
    assert allowed.remaining == 4
    assert allowed.degraded is False
    assert redis_client.calls[0][0] == ["cinema:ratelimit:v1:test:booking:user:7"]

    redis_client.response = [0, 0, 12500]
    rejected = limiter.check(rule, "user:7")
    assert rejected.allowed is False
    assert rejected.retry_after_seconds == 13

    # Redis outage fails open and trips breaker to avoid repeated timeouts.
    redis_client.fail = True
    degraded_1 = limiter.check(rule, "user:7")
    assert degraded_1.allowed is True
    assert degraded_1.degraded is True
    assert breaker.state == CircuitState.OPEN

    calls_before_open = len(redis_client.calls)
    degraded_2 = limiter.check(rule, "user:7")
    assert degraded_2.allowed is True
    assert degraded_2.degraded is True
    assert len(redis_client.calls) == calls_before_open


def _build_rate_limited_app(
    *,
    booking_max_in_flight: int = 0,
    auth_limit: int = 2,
    booking_limit: int = 2,
    read_limit: int = 3,
):
    clock = FakeWallClock(2000.0)
    limiter = InMemoryRateLimiter(clock=clock)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        session.add(
            MovieModel(
                id=1,
                title="Dune",
                description="Sci-fi",
                duration_minutes=166,
                release_date=datetime(2030, 1, 1, tzinfo=UTC).date(),
            )
        )
        session.commit()

    settings = Settings(
        database_url="sqlite://",
        jwt_secret_key="test-secret-key-with-at-least-thirty-two-bytes",
        rate_limit_enabled=True,
        rate_limit_window_seconds=60,
        rate_limit_auth_requests=auth_limit,
        rate_limit_booking_requests=booking_limit,
        rate_limit_read_requests=read_limit,
        booking_max_in_flight_per_worker=booking_max_in_flight,
        metrics_enabled=True,
    )
    app = create_app(settings, factory, rate_limiter=limiter)
    return app, settings, engine, clock


def test_rate_limit_middleware_enforces_headers_429_and_health_bypass():
    app, _, engine, clock = _build_rate_limited_app(read_limit=2, auth_limit=1)
    try:
        with TestClient(app) as client:
            r1 = client.get("/movies")
            assert r1.status_code == 200
            assert r1.headers["X-RateLimit-Limit"] == "2"
            assert r1.headers["X-RateLimit-Remaining"] == "1"

            r2 = client.get("/movies")
            assert r2.status_code == 200
            assert r2.headers["X-RateLimit-Remaining"] == "0"

            r3 = client.get("/movies")
            assert r3.status_code == 429
            assert r3.json()["code"] == "rate_limit_exceeded"
            assert int(r3.headers["Retry-After"]) >= 1
            assert r3.headers["X-RateLimit-Remaining"] == "0"

            # Health & readiness probes bypass rate limiting even after read quota is exhausted.
            assert client.get("/health").status_code == 200
            assert client.get("/ready").status_code == 200

            # Auth rule has its own independent bucket.
            a1 = client.post("/auth/login", json={"email": "nobody@example.com", "password": "secret"})
            assert a1.status_code == 401
            a2 = client.post("/auth/login", json={"email": "nobody@example.com", "password": "secret"})
            assert a2.status_code == 429

            clock.advance(61.0)
            assert client.get("/movies").status_code == 200
    finally:
        engine.dispose()


def test_rate_limit_middleware_uses_authenticated_users_and_trusted_proxy_addresses():
    app, settings, engine, _ = _build_rate_limited_app(read_limit=1)
    proxied_app = ProxyHeadersMiddleware(app, trusted_hosts="127.0.0.1")
    token_user_1 = create_access_token(1, settings)
    token_user_2 = create_access_token(2, settings)
    try:
        with TestClient(proxied_app, client=("192.0.2.10", 1234)) as client:
            assert client.get("/movies", headers={"Authorization": f"Bearer {token_user_1}"}).status_code == 200
            assert client.get("/movies", headers={"Authorization": f"Bearer {token_user_1}"}).status_code == 429
            # Different authenticated user on same client IP keeps its own quota.
            assert client.get("/movies", headers={"Authorization": f"Bearer {token_user_2}"}).status_code == 200

            assert client.get("/movies", headers={"X-Forwarded-For": "203.0.113.10"}).status_code == 200
            assert client.get("/movies", headers={"X-Forwarded-For": "203.0.113.11"}).status_code == 429

        with TestClient(proxied_app, client=("127.0.0.1", 1234)) as client:
            assert client.get("/movies", headers={"X-Forwarded-For": "203.0.113.10"}).status_code == 200
            assert client.get("/movies", headers={"X-Forwarded-For": "203.0.113.11"}).status_code == 200
            assert client.get("/movies", headers={"X-Forwarded-For": "203.0.113.10"}).status_code == 429
    finally:
        engine.dispose()


def test_rate_limit_runs_before_booking_admission_and_create_app_wires_redis(monkeypatch):
    fake_redis = FakeScriptRedis()
    fake_redis.response = [0, 0, 5000]
    monkeypatch.setattr("app.main._build_redis_client", lambda _settings: fake_redis)

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    settings = Settings(
        database_url="sqlite://",
        jwt_secret_key="test-secret-key-with-at-least-thirty-two-bytes",
        rate_limit_enabled=True,
        rate_limit_booking_requests=1,
        booking_max_in_flight_per_worker=1,
        metrics_enabled=True,
    )
    app = create_app(settings, factory)
    token = create_access_token(5, settings)
    try:
        with TestClient(app) as client:
            from experiments.phase2.collect import metric_delta

            before = client.get("/metrics").text
            response = client.post(
                "/bookings",
                headers={"Authorization": f"Bearer {token}"},
                json={"showtime_id": 1, "seat_ids": [1]},
            )
            assert response.status_code == 429
            assert response.json()["code"] == "rate_limit_exceeded"
            after = client.get("/metrics").text
            assert 'cinema_rate_limit_decisions_total{outcome="rejected",rule="booking"}' in after
            # BookingAdmissionMiddleware never admitted or rejected the request because 429 happened first.
            delta = metric_delta(before, after)
            assert delta["booking_admitted"] == 0
            assert delta["booking_rejected"] == 0
    finally:
        engine.dispose()
