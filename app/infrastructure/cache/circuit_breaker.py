from collections.abc import Callable
from enum import StrEnum
import threading
from time import monotonic


class CircuitOpenError(Exception):
    """Mạch đang mở hoặc đã có yêu cầu thăm dò phục hồi."""


class CircuitState(StrEnum):
    CLOSED = "closed"
    HALF_OPEN = "half_open"
    OPEN = "open"


_STATE_CODES = {
    CircuitState.CLOSED: 0,
    CircuitState.HALF_OPEN: 1,
    CircuitState.OPEN: 2,
}


class CircuitBreaker:
    """Bộ ngắt mạch ba trạng thái, an toàn giữa các luồng, cho dịch vụ phụ trợ."""

    def __init__(
        self,
        failure_threshold: int = 5,
        recovery_seconds: float = 15.0,
        *,
        clock: Callable[[], float] = monotonic,
        on_state_change: Callable[[CircuitState, CircuitState], None] | None = None,
    ) -> None:
        if failure_threshold < 1:
            raise ValueError("failure_threshold must be at least 1")
        if recovery_seconds <= 0:
            raise ValueError("recovery_seconds must be positive")
        self._failure_threshold = failure_threshold
        self._recovery_seconds = recovery_seconds
        self._clock = clock
        self._on_state_change = on_state_change
        self._lock = threading.RLock()
        self._state = CircuitState.CLOSED
        self._generation = 0
        self._failure_count = 0
        self._opened_at = 0.0

    @property
    def state(self) -> CircuitState:
        with self._lock:
            return self._state

    @property
    def state_code(self) -> int:
        return _STATE_CODES[self.state]

    def call[T](self, operation: Callable[[], T]) -> T:
        generation = self._acquire()
        try:
            result = operation()
        except Exception:
            self._record_failure(generation)
            raise
        self._record_success(generation)
        return result

    def _acquire(self) -> int:
        with self._lock:
            # Chỉ cho phép một yêu cầu thăm dò trong trạng thái nửa mở.
            if self._state == CircuitState.HALF_OPEN:
                raise CircuitOpenError
            if self._state == CircuitState.OPEN:
                if self._clock() - self._opened_at < self._recovery_seconds:
                    raise CircuitOpenError
                self._transition(CircuitState.HALF_OPEN)
            return self._generation

    def _record_success(self, generation: int) -> None:
        with self._lock:
            if generation != self._generation:
                return
            self._failure_count = 0
            if self._state == CircuitState.HALF_OPEN:
                self._transition(CircuitState.CLOSED)

    def _record_failure(self, generation: int) -> None:
        with self._lock:
            if generation != self._generation:
                return
            self._failure_count += 1
            if self._state == CircuitState.HALF_OPEN or self._failure_count >= self._failure_threshold:
                self._opened_at = self._clock()
                self._transition(CircuitState.OPEN)

    def _transition(self, target: CircuitState) -> None:
        previous = self._state
        self._state = target
        # Bỏ qua kết quả của các thao tác bắt đầu ở trạng thái mạch trước đó.
        self._generation += 1
        if self._on_state_change is not None:
            self._on_state_change(previous, target)
