from collections.abc import Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.booking_admission import BookingAdmissionMiddleware
from app.api.rate_limit import RateLimiter, RateLimitMiddleware
from app.api.routes.seat_holds import router as seat_holds_router
from app.api.routes import (
    analytics_router,
    auth_router,
    bookings_router,
    movies_router,
    rooms_router,
    showtimes_router,
)
from app.core.config import Settings, get_settings
from app.core.exceptions import (
    AdminAccessRequiredError,
    AdminBookingForbiddenError,
    ApplicationError,
    BookingNotFoundError,
    IdempotencyKeyConflictError,
    InvalidBookingError,
    InvalidCredentialsError,
    InvalidIdempotencyKeyError,
    InvalidTokenError,
    MovieNotFoundError,
    SeatAlreadyBookedError,
    SeatDoesNotBelongToRoomError,
    SeatHoldConflictError,
    SeatHoldNotFoundError,
    SeatNotFoundError,
    ShowtimeNotFoundError,
    UnauthorizedBookingAccessError,
    UserAlreadyExistsError,
)
from app.infrastructure.database.session import build_session_factory
from app.application.ports.catalog_cache import CatalogCache


def _error_response(status_code: int, detail: str, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"detail": detail}, headers=headers)


def _register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApplicationError)
    async def handle_application_error(_: Request, exc: ApplicationError) -> JSONResponse:
        if isinstance(exc, SeatHoldConflictError):
            return JSONResponse({"detail": str(exc), "code": exc.code}, status_code=409)
        if isinstance(exc, SeatHoldNotFoundError):
            return _error_response(404, str(exc))
        if isinstance(exc, InvalidIdempotencyKeyError):
            return JSONResponse({"detail": str(exc), "code": "invalid_idempotency_key"}, status_code=400)
        if isinstance(exc, IdempotencyKeyConflictError):
            return JSONResponse({"detail": str(exc), "code": "idempotency_key_conflict"}, status_code=409)
        if isinstance(exc, (UserAlreadyExistsError, SeatAlreadyBookedError)):
            return _error_response(409, str(exc))
        if isinstance(exc, (MovieNotFoundError, ShowtimeNotFoundError, SeatNotFoundError, BookingNotFoundError)):
            return _error_response(404, str(exc))
        if isinstance(exc, (UnauthorizedBookingAccessError, AdminAccessRequiredError, AdminBookingForbiddenError)):
            return _error_response(403, str(exc))
        if isinstance(exc, (InvalidCredentialsError, InvalidTokenError)):
            return _error_response(401, str(exc), {"WWW-Authenticate": "Bearer"})
        if isinstance(exc, (InvalidBookingError, SeatDoesNotBelongToRoomError)):
            return _error_response(422, str(exc))
        return _error_response(400, str(exc))


def _build_redis_client(configured_settings: Settings):
    from redis import Redis
    from redis.backoff import NoBackoff
    from redis.retry import Retry

    return Redis.from_url(
        configured_settings.redis_url,
        socket_timeout=configured_settings.redis_timeout,
        socket_connect_timeout=configured_settings.redis_timeout,
        retry=Retry(NoBackoff(), 0),
    )


def _build_cache_circuit_breaker(configured_settings: Settings):
    from app.infrastructure.cache.circuit_breaker import CircuitBreaker, CircuitState

    state_codes = {
        CircuitState.CLOSED: 0,
        CircuitState.HALF_OPEN: 1,
        CircuitState.OPEN: 2,
    }
    on_state_change = None
    if configured_settings.metrics_enabled:
        from app.infrastructure.observability import CACHE_CIRCUIT_STATE, CACHE_CIRCUIT_TRANSITIONS

        CACHE_CIRCUIT_STATE.set(0)

        def record_transition(previous: CircuitState, target: CircuitState) -> None:
            CACHE_CIRCUIT_TRANSITIONS.labels(previous.value, target.value).inc()
            CACHE_CIRCUIT_STATE.set(state_codes[target])

        on_state_change = record_transition

    return CircuitBreaker(
        failure_threshold=configured_settings.cache_circuit_breaker_failure_threshold,
        recovery_seconds=configured_settings.cache_circuit_breaker_recovery_seconds,
        on_state_change=on_state_change,
    )


class ApiPrefixMiddleware:
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and not scope.get("root_path") and scope["path"].startswith("/api/"):
            scope = {**scope, "root_path": "/api"}
        await self.app(scope, receive, send)


def create_app(
    settings: Settings | None = None,
    session_factory: Callable[[], Session] | None = None,
    catalog_cache: CatalogCache | None = None,
    rate_limiter: RateLimiter | None = None,
) -> FastAPI:
    configured_settings = settings or get_settings()
    cache = catalog_cache
    if cache is None and configured_settings.catalog_cache_enabled:
        from app.infrastructure.cache.catalog_cache import RedisCatalogCache

        breaker = (
            _build_cache_circuit_breaker(configured_settings)
            if configured_settings.cache_circuit_breaker_enabled
            else None
        )
        cache = RedisCatalogCache(
            _build_redis_client(configured_settings),
            configured_settings.catalog_cache_namespace,
            configured_settings.catalog_cache_ttl,
            circuit_breaker=breaker,
        )

    limiter = rate_limiter
    if limiter is None and configured_settings.rate_limit_enabled:
        from app.api.rate_limit import RedisRateLimiter
        from app.infrastructure.cache.circuit_breaker import CircuitBreaker

        limiter = RedisRateLimiter(
            _build_redis_client(configured_settings),
            configured_settings.rate_limit_namespace,
            circuit_breaker=CircuitBreaker(
                failure_threshold=configured_settings.cache_circuit_breaker_failure_threshold,
                recovery_seconds=configured_settings.cache_circuit_breaker_recovery_seconds,
            ),
        )

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        try:
            yield
        finally:
            if catalog_cache is None and cache is not None:
                cache.close()
            if rate_limiter is None and limiter is not None:
                limiter.close()
            if session_factory is None:
                app.state.session_factory.kw["bind"].dispose()

    app = FastAPI(
        title="Cinema Booking System API",
        version="1.0.0",
        description="Phase 1 cinema ticket booking backend.",
        lifespan=lifespan,
    )
    app.state.settings = configured_settings
    app.state.session_factory = session_factory or build_session_factory(configured_settings)
    app.state.catalog_cache = cache
    app.state.rate_limiter = limiter
    if configured_settings.booking_max_in_flight_per_worker:
        app.add_middleware(BookingAdmissionMiddleware,
                           limit=configured_settings.booking_max_in_flight_per_worker,
                           metrics=configured_settings.metrics_enabled)
    if limiter is not None:
        app.add_middleware(RateLimitMiddleware, limiter=limiter, settings=configured_settings)
    if configured_settings.metrics_enabled:
        from app.infrastructure.observability import MetricsMiddleware, instrument_engine
        engine = getattr(app.state.session_factory, "kw", {}).get("bind")
        if engine is not None:
            instrument_engine(engine)
        app.add_middleware(MetricsMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=configured_settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[
            "Idempotency-Replayed",
            "Retry-After",
            "X-RateLimit-Limit",
            "X-RateLimit-Remaining",
            "X-RateLimit-Reset",
        ],
    )
    app.add_middleware(ApiPrefixMiddleware)
    from pathlib import Path
    from fastapi.staticfiles import StaticFiles

    static_dir = Path("static")
    uploads_dir = static_dir / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    _register_exception_handlers(app)
    app.include_router(analytics_router)
    app.include_router(auth_router)
    app.include_router(movies_router)
    app.include_router(rooms_router)
    app.include_router(showtimes_router)
    app.include_router(bookings_router)
    app.include_router(seat_holds_router)

    @app.get("/health", tags=["System"], summary="Health check")
    def health_check() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/ready", tags=["System"])
    def readiness() -> JSONResponse:
        try:
            with app.state.session_factory() as session:
                session.execute(text("SELECT 1"))
            return JSONResponse({"status": "ready"})
        except Exception:
            return JSONResponse({"status": "not_ready"}, status_code=503)

    @app.get("/metrics", include_in_schema=False)
    def metrics() -> Response:
        if not configured_settings.metrics_enabled:
            raise HTTPException(404)
        from app.infrastructure.observability import metrics_bytes
        return Response(metrics_bytes(), media_type="text/plain; version=0.0.4; charset=utf-8")

    return app


app = create_app()
