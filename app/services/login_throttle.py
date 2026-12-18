import time
from collections import defaultdict, deque


class LoginThrottle:
    """In-memory sliding window of failed logins per client key (IP + username)."""

    def __init__(self, max_failures: int = 10, window_seconds: float = 15 * 60) -> None:
        self._max_failures = max_failures
        self._window_seconds = window_seconds
        self._failures: defaultdict[str, deque[float]] = defaultdict(deque)

    def _prune(self, key: str, now: float) -> deque[float]:
        attempts = self._failures[key]
        while attempts and now - attempts[0] > self._window_seconds:
            attempts.popleft()
        return attempts

    def is_blocked(self, key: str) -> bool:
        return len(self._prune(key, time.monotonic())) >= self._max_failures

    def register_failure(self, key: str) -> None:
        self._prune(key, time.monotonic()).append(time.monotonic())

    def reset(self, key: str) -> None:
        self._failures.pop(key, None)


login_throttle = LoginThrottle()
