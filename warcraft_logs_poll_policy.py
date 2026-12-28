"""Inactive, provider-independent refresh eligibility policy for phase WCL-03.

Only an advisory time decision over caller-supplied, revision-scoped state.
No provider, database, clock, lease acquisition, worker, or runtime registration.
"""
from dataclasses import dataclass

from warcraft_logs_contract import IDLE_POLL_SECONDS, LIVE_POLL_SECONDS

MAX_TIME = (1 << 53) - 1
MAX_BACKOFF_SECONDS = 3600


@dataclass(frozen=True)
class PollDecision:
    eligible: bool
    next_at_s: int | None
    reason: str
    interval_s: int | None


def _blocked(reason):
    return PollDecision(False, None, reason, None)


def _timestamp(value):
    return type(value) is int and 0 <= value <= MAX_TIME


def plan_refresh(*, now_s, state, last_attempt_s, consecutive_failures,
                 retry_not_before_s, quota_not_before_s, lease_until_s,
                 module_enabled, contract_verified, scope_current, quota_approved):
    """Decide when a previously identified report may be refreshed.

    All times are UTC epoch seconds, from the same clock. A caller must supply
    durable state for the exact config/report revision and re-check its quota
    approval, permission, and lease atomically immediately before any work.
    This result does not reserve quota or guarantee exclusivity.
    Scope approval is permission to attempt revalidation, not permission to
    publish cached report contents; publication requires fresh public scope.
    """
    if module_enabled is not True:
        return _blocked("disabled")
    if contract_verified is not True:
        return _blocked("contract_unverified")
    if scope_current is not True:
        return _blocked("scope_unverified")
    if (not _timestamp(now_s) or
            type(state) is not str or state not in ("live", "recent", "stale", "inactive", "unknown") or
            type(consecutive_failures) is not int or not 0 <= consecutive_failures <= MAX_TIME or
            any(v is not None and not _timestamp(v) for v in
                (last_attempt_s, retry_not_before_s, quota_not_before_s, lease_until_s)) or
            (last_attempt_s is not None and last_attempt_s > now_s) or
            (last_attempt_s is None and consecutive_failures != 0)):
        return _blocked("invalid_state")

    interval = LIVE_POLL_SECONDS if state in ("live", "recent") else IDLE_POLL_SECONDS
    if quota_approved is not True:
        # A reset timestamp alone cannot establish that the next request fits
        # the remaining budget. Require independent, current approval.
        return PollDecision(False, None, "quota_unapproved", interval)

    if last_attempt_s is None:
        scheduled = now_s
    else:
        delay = interval
        if consecutive_failures:
            # Exponential delay based on failed attempts, not successful
            # observations. Cap both the exponent and the final delay.
            delay = min(MAX_BACKOFF_SECONDS, interval * (2 ** min(consecutive_failures, 12)))
        scheduled = last_attempt_s + delay
    if scheduled > MAX_TIME:
        return _blocked("invalid_state")

    due_at = max(scheduled, retry_not_before_s or 0, quota_not_before_s or 0, lease_until_s or 0)
    if due_at > now_s:
        return PollDecision(False, due_at, "not_due", interval)
    return PollDecision(True, due_at, "eligible", interval)
