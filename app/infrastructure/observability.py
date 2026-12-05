from contextlib import contextmanager
from contextvars import ContextVar
import os
from pathlib import Path
from time import perf_counter, perf_counter_ns

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, REGISTRY, generate_latest, multiprocess
from sqlalchemy import event
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.pool import QueuePool

REQUESTS = Counter("cinema_http_requests_total", "HTTP requests", ["method", "route", "status"])
LATENCY = Histogram("cinema_http_duration_seconds", "HTTP latency", ["method", "route"],
                    buckets=(.005, .01, .025, .05, .1, .25, .5, 1, 2, 5, 10))
SQL_QUERIES = Counter("cinema_sql_queries_total", "SQL statements executed")
SQL_TIME = Histogram("cinema_sql_duration_seconds", "SQL execution duration")
POOL_ACTIVE = Gauge("cinema_db_connections", "Checked-out API connections", multiprocess_mode="livesum")
POOL_TIMEOUTS = Counter("cinema_db_pool_timeouts_total", "Pool acquisition timeouts")
CACHE_OPERATIONS = Counter("cinema_cache_operations_total", "Catalog cache operations", ["outcome"])
CACHE_CIRCUIT_TRANSITIONS = Counter(
    "cinema_cache_circuit_transitions_total",
    "Catalog cache circuit breaker state transitions",
    ["from_state", "to_state"],
)
CACHE_CIRCUIT_STATE = Gauge(
    "cinema_cache_circuit_state",
    "Catalog cache circuit breaker state (0=closed, 1=half_open, 2=open)",
    multiprocess_mode="livemax",
)
RATE_LIMIT_DECISIONS = Counter(
    "cinema_rate_limit_decisions_total",
    "Rate limit decisions",
    ["rule", "outcome"],
)
WORKER_REQUESTS = Counter("cinema_worker_requests_total", "Requests by worker", ["pid"])
BOOKING_TIMING = Histogram("cinema_booking_stage_seconds", "Booking timing by stage and outcome",
                           ["stage", "outcome"],
                           buckets=(.001, .005, .01, .025, .05, .1, .25, .5, 1, 2, 3, 5, 10))
booking_scope = ContextVar("booking_scope", default=False)
seat_hold_lock_times: ContextVar[list[float] | None] = ContextVar("seat_hold_lock_times", default=None)
BOOKING_ADMISSION = Counter("cinema_booking_admission_total", "Booking admission decisions", ["outcome", "pid"])
BOOKING_IDEMPOTENCY = Counter("cinema_booking_idempotency_total", "Keyed booking outcomes", ["outcome"])
BOOKING_IN_FLIGHT = Gauge("cinema_booking_in_flight", "Admitted booking requests in progress",
                         multiprocess_mode="livemax")


def record_booking_commit() -> None:
    """Ghi thời điểm commit thành công trước phản hồi HTTP trong phép đo có kiểm soát."""
    trace = os.environ.get("BOOKING_COMMIT_TRACE_DIR")
    if not trace:
        return
    stamp = perf_counter_ns()
    try:
        with (Path(trace) / f"{os.getpid()}.log").open("ab", buffering=0) as stream:
            stream.write(f"{stamp}\n".encode("ascii"))
    except OSError:
        # Runner sẽ từ chối vết đo không khớp số bản ghi đã commit.
        # Không biến giao dịch thành công thành lỗi HTTP chỉ vì ghi vết thất bại.
        pass


def is_booking_post(scope) -> bool:
    root = scope.get("root_path", "")
    path = scope.get("path", "")
    if root and path.startswith(root + "/"):
        path = path[len(root):]
    return scope.get("method") == "POST" and path in {"/bookings", "/bookings/"}


@contextmanager
def booking_stage(stage: str):
    if not booking_scope.get():
        yield
        return
    started = perf_counter()
    outcome = "ok"
    try:
        yield
    except PoolTimeoutError:
        outcome = "timeout"
        raise
    except BaseException:
        outcome = "error"
        raise
    finally:
        BOOKING_TIMING.labels(stage, outcome).observe(perf_counter() - started)


class BookingMeasuredPool(QueuePool):
    def connect(self):
        # Pool.connect chỉ được gọi khi phiên ORM thực sự cần kết nối.
        with booking_stage("acquire"):
            return super().connect()


def metrics_bytes() -> bytes:
    if os.environ.get("PROMETHEUS_MULTIPROC_DIR"):
        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry)
        return generate_latest(registry)
    return generate_latest(REGISTRY)


def instrument_engine(engine) -> None:
    if getattr(engine, "_cinema_instrumented", False):
        return
    engine._cinema_instrumented = True

    @event.listens_for(engine, "before_cursor_execute")
    def before(conn, cursor, statement, parameters, context, executemany):
        context._cinema_started = perf_counter()
        SQL_QUERIES.inc()

    @event.listens_for(engine, "after_cursor_execute")
    def after(conn, cursor, statement, parameters, context, executemany):
        elapsed = perf_counter() - context._cinema_started
        SQL_TIME.observe(elapsed)
        lock_times = seat_hold_lock_times.get()
        if lock_times is not None and context.execution_options.get("cinema_seat_hold_lock"):
            lock_times.append(elapsed)

    @event.listens_for(engine, "handle_error")
    def failed(context):
        started = getattr(context.execution_context, "_cinema_started", None)
        if started is not None:
            SQL_TIME.observe(perf_counter() - started)

    @event.listens_for(engine, "checkout")
    def checkout(dbapi_connection, record, proxy):
        POOL_ACTIVE.inc()
        if booking_scope.get():
            record.record_info["cinema_booking_checkout"] = perf_counter()

    @event.listens_for(engine, "checkin")
    def checkin(dbapi_connection, record):
        POOL_ACTIVE.dec()
        started = record.record_info.pop("cinema_booking_checkout", None)
        if started is not None:
            BOOKING_TIMING.labels("hold", "ok").observe(perf_counter() - started)


class MetricsMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        started, status = perf_counter(), 500

        async def capture(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        booking = is_booking_post(scope)
        token = booking_scope.set(booking)
        lock_stage = None
        if scope["method"] == "POST":
            parts = scope.get("path", "").strip("/").split("/")
            if parts[-1:] == ["seat-holds"]:
                lock_stage = "seat_hold_create_lock"
            elif parts[-3:-2] == ["seat-holds"] and parts[-1] == "confirm":
                lock_stage = "seat_hold_confirm_lock"
        lock_times = [] if lock_stage else None
        lock_token = seat_hold_lock_times.set(lock_times)
        try:
            await self.app(scope, receive, capture)
        except PoolTimeoutError:
            POOL_TIMEOUTS.inc()
            raise
        finally:
            # Khôi phục ngữ cảnh để số liệu không rò rỉ sang yêu cầu khác.
            booking_scope.reset(token)
            seat_hold_lock_times.reset(lock_token)
            if lock_times:
                BOOKING_TIMING.labels(lock_stage, "ok").observe(sum(lock_times))
            route = ("/bookings" if scope.get("cinema.booking_overloaded")
                     else getattr(scope.get("route"), "path", "unmatched"))
            if route not in {"/metrics", "/ready", "/health"}:
                REQUESTS.labels(scope["method"], route, str(status)).inc()
                LATENCY.labels(scope["method"], route).observe(perf_counter() - started)
                WORKER_REQUESTS.labels(str(os.getpid())).inc()
