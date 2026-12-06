"""Per-user sliding-window quota limiter (spec 001)."""
from collections import deque
from dataclasses import dataclass


@dataclass(frozen=True)
class QuotaPolicy:
    limit: int
    window_seconds: float

    def __post_init__(self):
        if type(self.limit) is not int or self.limit < 1:
            raise ValueError("limit must be an int >= 1")
        if isinstance(self.window_seconds, bool) or not isinstance(self.window_seconds, (int, float)) or self.window_seconds <= 0:
            raise ValueError("window_seconds must be > 0")


@dataclass(frozen=True)
class QuotaDecision:
    allowed: bool
    remaining: int
    retry_after: float


class QuotaTracker:
    def __init__(self, policy, overrides=None):
        self._policy = policy
        self._overrides = dict(overrides or {})
        self._events = {}

    def _prune(self, user_id, now):
        self._check_user(user_id)
        q = self._events.get(user_id)
        window = self._overrides.get(user_id, self._policy).window_seconds
        if q is not None:
            while q and q[0] <= now - window:
                q.popleft()
            if not q:
                del self._events[user_id]
        return self._events.get(user_id)

    @staticmethod
    def _check_user(user_id):
        if not isinstance(user_id, str) or not user_id:
            raise ValueError("user_id must be a non-empty str")

    def check(self, user_id, now):
        self._check_user(user_id)
        q = self._events.get(user_id)
        if q and now < q[-1]:
            raise ValueError("now went backwards")
        policy = self._overrides.get(user_id, self._policy)
        q = self._prune(user_id, now)
        count = len(q) if q else 0
        if count < policy.limit:
            self._events.setdefault(user_id, deque()).append(now)
            return QuotaDecision(True, policy.limit - count - 1, 0.0)
        return QuotaDecision(False, 0, q[0] + policy.window_seconds - now)

    def usage(self, user_id, now):
        q = self._prune(user_id, now)
        return len(q) if q else 0

    def reset(self, user_id=None):
        if user_id is None:
            self._events.clear()
        else:
            self._events.pop(user_id, None)
