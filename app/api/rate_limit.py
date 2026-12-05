import asyncio
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
import math
import re
import threading
import time
from typing import Protocol
from uuid import uuid4

from fastapi.responses import JSONResponse
from redis import Redis
from redis.exceptions import RedisError

from app.core.config import Settings
from app.core.exceptions import InvalidTokenError
from app.core.security import decode_access_token
from app.infrastructure.cache.circuit_breaker import CircuitBreaker, CircuitOpenError
from app.infrastructure.observability import RATE_LIMIT_DECISIONS

_SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local now_ms = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]
local cutoff = now_ms - window_ms

redis.call('ZREMRANGEBYSCORE', key, '-inf', cutoff)
local count = redis.call('ZCARD', key)
if count >= limit then
  local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
  local retry_ms = window_ms
  if oldest[2] ~= nil then
    retry_ms = math.max(1000, (tonumber(oldest[2]) + window_ms) - now_ms)
  end
  return {0, 0, retry_ms}
end

redis.call('ZADD', key, now_ms, member)
redis.call('PEXPIRE', key, window_ms)
return {1, limit - count - 1, window_ms}
"""

_SEAT_HOLD_CONFIRM_RE = re.compile(r"^/seat-holds/[^/]+/confirm$")


@dataclass(frozen=True, slots=True)
class RateLimitRule:
    name: str
    limit: int
    window_seconds: int


@dataclass(frozen=True, slots=True)
class RateLimitDecision:
    allowed: bool
    limit: int
    remaining: int
    retry_after_seconds: int
    reset_epoch_seconds: int
    degraded: bool = False


class RateLimiter(Protocol):
    def check(self, rule: RateLimitRule, subject: str) -> RateLimitDecision: ...

    def close(self) -> None: ...


class InMemoryRateLimiter:
    """Giới hạn theo cửa sổ trượt, an toàn giữa các luồng trong một tiến trình."""

    def __init__(self, *, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}
        self._checks = 0

    def check(self, rule: RateLimitRule, subject: str) -> RateLimitDecision:
        now = self._clock()
        cutoff = now - rule.window_seconds
        bucket_key = f"{rule.name}:{subject}"
        with self._lock:
            self._checks += 1
            if self._checks % 256 == 0:
                self._prune_expired(now)
            bucket = self._buckets.setdefault(bucket_key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= rule.limit:
                oldest = bucket[0]
                retry_after = max(1, math.ceil((oldest + rule.window_seconds) - now))
                return RateLimitDecision(
                    allowed=False,
                    limit=rule.limit,
                    remaining=0,
                    retry_after_seconds=retry_after,
                    reset_epoch_seconds=math.ceil(oldest + rule.window_seconds),
                )
            bucket.append(now)
            remaining = max(0, rule.limit - len(bucket))
            return RateLimitDecision(
                allowed=True,
                limit=rule.limit,
                remaining=remaining,
                retry_after_seconds=0,
                reset_epoch_seconds=math.ceil(now + rule.window_seconds),
            )

    def _prune_expired(self, now: float) -> None:
        stale = [key for key, entries in self._buckets.items() if not entries or entries[-1] <= now - 3600]
        for key in stale:
            del self._buckets[key]

    def close(self) -> None:
        with self._lock:
            self._buckets.clear()


class RedisRateLimiter:
    """Giới hạn phân tán theo cửa sổ trượt bằng lệnh Lua nguyên tử trên Redis."""

    def __init__(
        self,
        client: Redis,
        namespace: str = "default",
        *,
        clock: Callable[[], float] = time.time,
        circuit_breaker: CircuitBreaker | None = None,
    ) -> None:
        self._client = client
        self._prefix = f"cinema:ratelimit:v1:{namespace}:"
        self._clock = clock
        self._breaker = circuit_breaker
        self._script = client.register_script(_SLIDING_WINDOW_LUA)

    def check(self, rule: RateLimitRule, subject: str) -> RateLimitDecision:
        now = self._clock()
        now_ms = int(now * 1000)
        window_ms = rule.window_seconds * 1000
        key = f"{self._prefix}{rule.name}:{subject}"
        # UUID phân biệt các yêu cầu đến trong cùng một mili giây.
        member = f"{now_ms}:{uuid4().hex}"

        def check_window():
            return self._script(keys=[key], args=[now_ms, window_ms, rule.limit, member])

        try:
            raw = self._breaker.call(check_window) if self._breaker is not None else check_window()
        except (CircuitOpenError, RedisError, OSError, ValueError, TypeError):
            # Redis gặp sự cố không được làm gián đoạn toàn bộ API.
            return self._fail_open(rule, now)

        allowed = bool(int(raw[0]))
        remaining = max(0, int(raw[1]))
        ttl_ms = max(0, int(raw[2]))
        retry_after = 0 if allowed else max(1, math.ceil(ttl_ms / 1000))
        reset_epoch = math.ceil((now_ms + ttl_ms) / 1000)
        return RateLimitDecision(
            allowed=allowed,
            limit=rule.limit,
            remaining=remaining,
            retry_after_seconds=retry_after,
            reset_epoch_seconds=reset_epoch,
        )

    @staticmethod
    def _fail_open(rule: RateLimitRule, now: float) -> RateLimitDecision:
        return RateLimitDecision(
            allowed=True,
            limit=rule.limit,
            remaining=rule.limit,
            retry_after_seconds=0,
            reset_epoch_seconds=math.ceil(now + rule.window_seconds),
            degraded=True,
        )

    def close(self) -> None:
        self._client.close()


class RateLimitMiddleware:
    """Middleware ASGI giới hạn theo endpoint và cho qua khi bộ giới hạn lỗi."""

    def __init__(
        self,
        app,
        limiter: RateLimiter,
        settings: Settings,
        *,
        offload_blocking: bool | None = None,
    ) -> None:
        self.app = app
        self._limiter = limiter
        self._settings = settings
        self._offload = isinstance(limiter, RedisRateLimiter) if offload_blocking is None else offload_blocking
        self._auth_rule = RateLimitRule("auth", settings.rate_limit_auth_requests, settings.rate_limit_window_seconds)
        self._booking_rule = RateLimitRule(
            "booking", settings.rate_limit_booking_requests, settings.rate_limit_window_seconds
        )
        self._read_rule = RateLimitRule("read", settings.rate_limit_read_requests, settings.rate_limit_window_seconds)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        method = scope.get("method", "GET").upper()
        path = self._normalized_path(scope)
        if method == "OPTIONS" or path in {"/health", "/ready", "/metrics"} or path.startswith("/static/"):
            return await self.app(scope, receive, send)

        rule = self._match_rule(method, path)
        if rule is None or rule.limit <= 0:
            return await self.app(scope, receive, send)

        subject = self._resolve_subject(scope, rule.name)
        decision = (
            await asyncio.to_thread(self._limiter.check, rule, subject)
            if self._offload
            else self._limiter.check(rule, subject)
        )

        if self._settings.metrics_enabled:
            outcome = "error" if decision.degraded else ("allowed" if decision.allowed else "rejected")
            RATE_LIMIT_DECISIONS.labels(rule.name, outcome).inc()

        rate_headers = [
            (b"x-ratelimit-limit", str(decision.limit).encode("ascii")),
            (b"x-ratelimit-remaining", str(decision.remaining).encode("ascii")),
            (b"x-ratelimit-reset", str(decision.reset_epoch_seconds).encode("ascii")),
        ]

        if not decision.allowed:
            headers = {
                "Retry-After": str(decision.retry_after_seconds),
                "X-RateLimit-Limit": str(decision.limit),
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": str(decision.reset_epoch_seconds),
            }
            response = JSONResponse(
                {
                    "detail": "Bạn đã gửi quá nhiều yêu cầu. Vui lòng thử lại sau giây lát.",
                    "code": "rate_limit_exceeded",
                },
                status_code=429,
                headers=headers,
            )
            return await response(scope, receive, send)

        async def send_with_rate_headers(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.extend(rate_headers)
                message = {**message, "headers": headers}
            await send(message)

        return await self.app(scope, receive, send_with_rate_headers)

    def _match_rule(self, method: str, path: str) -> RateLimitRule | None:
        if method == "POST" and path in {"/auth/login", "/auth/register"}:
            return self._auth_rule
        if method == "POST" and (
            path in {"/bookings", "/seat-holds"} or _SEAT_HOLD_CONFIRM_RE.match(path) is not None
        ):
            return self._booking_rule
        return self._read_rule

    def _resolve_subject(self, scope, rule_name: str) -> str:
        if rule_name != "auth":
            auth_header = self._get_header(scope, b"authorization")
            if auth_header and auth_header.lower().startswith("bearer "):
                token = auth_header[7:].strip()
                if token:
                    try:
                        user_id = decode_access_token(token, self._settings)
                        return f"user:{user_id}"
                    except InvalidTokenError:
                        pass
        return f"ip:{self._client_ip(scope)}"

    def _client_ip(self, scope) -> str:
        # Uvicorn chỉ xử lý địa chỉ chuyển tiếp từ các proxy được tin cậy.
        client = scope.get("client")
        if client and len(client) >= 1 and client[0]:
            return str(client[0])
        return "unknown"

    @staticmethod
    def _get_header(scope, name: bytes) -> str | None:
        for header_name, header_value in scope.get("headers", []):
            if header_name.lower() == name:
                return header_value.decode("latin-1")
        return None

    @staticmethod
    def _normalized_path(scope) -> str:
        root = scope.get("root_path", "")
        path = scope.get("path", "")
        if root and path.startswith(root + "/"):
            path = path[len(root):]
        if path != "/" and path.endswith("/"):
            path = path.rstrip("/")
        return path or "/"
