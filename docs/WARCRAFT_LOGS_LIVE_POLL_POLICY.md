# Phase 3 — inactive, deterministic refresh policy

This slice prepares the **decision** for a future background refresh of known
reports. No provider contract, query, runtime registration, settings, database,
background job, or activation is added. The policy is a pure function. Tests
use fictional times and approvals only.

- Confirmed active or recently active state: 5 minute baseline; stale,
  inactive, or unknown: 15 minute baseline, consistent with the read model.
- Schedule from the last attempt rather than the last successful observation.
  Repeated failures increase delay exponentially (initial failure doubles the
  interval) up to one hour. Respect a longer independent retry/reset/lease
  timestamp; no manual or browser action overrides it.
- A disabled module, unverified contract, uncertain/revoked scope, malformed
  or future attempt timestamp, or missing current quota approval is never
  eligible. A passed reset time does not imply available quota. No guessed
  per-query cost or unconfirmed provider field is used.
- All inputs must later come from durable state scoped to the exact report,
  guild and configuration revision, with UTC timestamps. The policy does not
  persist anything or itself acquire a lease or reserve quota. A future worker
  must obtain an atomic claim plus budget reservation, recheck all gates after
  claiming and before a request, and discard stale/revoked results before
  publication. Never drive network refresh from dashboard page views.
- A prior scope approval only permits attempting revalidation; it does not
  authorize display. Revalidate actual public visibility and guild/realm/region/
  zone before publishing any result. Stale data must not be presented as live.

Run: `PYTHONPATH=. python3 -m unittest discover -s tests -p test_warcraft_logs_poll_policy.py -v`.

No real poll or duplicate-request prevention is claimed. Actual concurrency,
quota cost/reset behavior, persistence, real upload cadence, privacy, and ACLs
remain staging acceptance items after the authenticated Forever contract is
proved. Existing activation and release gates are unchanged.
