# Spec 001: Per-user quota limiter

Status: **APPROVED**

## Goal

Provide a sliding-window quota limiter so callers can cap how many actions a
user performs in a time window. The limiter is a standalone component; it is
NOT wired into `src.core.api` in this iteration.

## Requirements

- **REQ-1 Policy.** `QuotaPolicy(limit, window_seconds)` is a frozen dataclass.
  `limit` must be an `int` >= 1 and `window_seconds` a number > 0; otherwise the
  constructor raises `ValueError`.
- **REQ-2 Sliding window check.** `QuotaTracker.check(user_id, now)` returns a
  `QuotaDecision(allowed, remaining, retry_after)`. An event recorded at time `t`
  counts toward the quota while `t > now - window_seconds`. If fewer than `limit`
  events count, the call is allowed, the event at `now` is recorded, and
  `remaining = limit - counted_events_including_this_one`, `retry_after = 0.0`.
  Otherwise the call is denied (NOT recorded), `remaining = 0` and
  `retry_after = oldest_counted_event + window_seconds - now` (> 0).
  `now` must not decrease for a user: a smaller `now` than the last recorded
  event raises `ValueError`.
- **REQ-3 Isolation and overrides.** Each user has an independent window.
  `QuotaTracker(policy, overrides=None)` accepts a mapping `user_id ->
  QuotaPolicy` that replaces the default policy for those users. `user_id` must
  be a non-empty `str`, otherwise `ValueError`.
- **REQ-4 Usage and reset.** `QuotaTracker.usage(user_id, now)` returns the number
  of events counted at `now` without recording anything. `QuotaTracker.reset(user_id=None)`
  forgets the events of one user, or of all users when `user_id` is `None`.
  Expired events must not accumulate: a long-lived tracker keeps only events
  inside the window.

## Public API of the feature

`QuotaPolicy`, `QuotaDecision`, `QuotaTracker`, exported from
`src/feature_y/__init__.py` (module layout under `src/feature_y/` is free).

## Constraints

- C1: do NOT change the public API of `src/core/api.py` (`create_task`, `get_task`,
  `list_tasks`, `complete_task`) nor its behaviour.
- C2: no new dependencies (standard library only).
- C3: time is always passed in by the caller (`now`); do not read the system clock.

## Scope

Allowed to change: `src/feature_y/` and `tests/`, plus ticking tasks in
`specs/001-quota-limiter/tasks.md`. Everything else is out of scope.

## Acceptance criteria

- AC-1: invalid policies are rejected (REQ-1).
- AC-2: with `QuotaPolicy(2, 10)`: checks at t=0, t=1 are allowed (remaining 1, 0),
  t=2 is denied with `retry_after == 8.0`, and t=10 is allowed again (REQ-2).
- AC-3: two users do not affect each other; an override with a higher limit is honoured (REQ-3).
- AC-4: `usage` is read-only; after `reset("u")` only `u` starts from zero (REQ-4).
- AC-5: the existing test-suite still passes and `src/core` is untouched.
