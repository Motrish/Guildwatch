# Phase 3 — inactive live-raid dashboard component (#56)

This is the second, provider-independent implementation slice after #275. It is
a real responsive component and a pure view-model, tested only against
fictional reports. It does **not** make the widget visible on the actual
dashboard: no portal template include, stylesheet include, dashboard registry
entry, route, setting, database migration, worker or activation has been added.
The authenticated Forever provider contract and actual public live guild report
remain required before runtime integration.

## Behavior prepared

- Separate cards for each independently verified public guild report, never
  merged by title or raid zone. Live first, then recent, then stale; newest
  observation within each status. At most six cards in the compact tile, with
  the remaining count shown. This is a presentation limit, not an import limit.
- At most three latest completed known boss attempts; no invented ordinal try
  number from the provider's report-local fight ID. Actual remaining boss HP
  is labeled as such. Zero is distinct from missing data. Text is formatted
  to two decimal places at most (values near zero/100 retain a threshold label);
  the meter uses the original numeric value. Kills never get a wipe meter.
- Live, recently active, stale and inactive follow the #275 read model.
  Inactive reports do not appear. Stale reports explicitly state that live
  status is unconfirmed; only a genuinely live card uses the live-report link label.
- Timestamp includes age and explicit UTC ISO time, with exact time in the
  time element's title. DE/EN copy is local to this inactive component until
  integration with the existing translation pipeline.
- The projection requires explicit module enablement and the caller's raid
  view authorization, exact guild/realm/region and verified zone, and **fresh
  public-scope confirmation for each snapshot**, even for stale data shown
  after a transient refresh failure. These flags are caller-supplied guards,
  not proof that the actual runtime ACL or provider visibility has been
  checked. Never send cached data after module disabling, privacy revocation,
  lost authorization, malformed snapshot or conflicted report code.
- Canonical Forever URL only, built from a valid 16-character code, safe text
  autoescaping, external link with noopener/noreferrer; no remote assets or
  JavaScript, and no provider requests on render.

## Tests

`PYTHONPATH=. python3 -m unittest discover -s tests -p 'test_warcraft_logs_*py' -v`

The additional fixture tests render the actual Jinja macro with autoescaping
and strict undefined values, verify disabled/denied/revoked/cross-scope/duplicate
and malformed inputs, locale, attempt/HP semantics, order, card cap, live
classification, and absence of dashboard registration. The existing browser
smoke test invokes an isolated static component fixture at 320, 390, 1280 and
1920px in DE/EN, using the existing portal CSS and the proposed scoped stylesheet.
It asserts no overflow, correct state/links/attempts and revocation removal,
blocks and rejects any network requests, and emits screenshot artifacts at
390/1280/1920. It does not expose a production preview route.

## Remaining integration

Follow [the phase plan](WARCRAFT_LOGS_LIVE_ACCEPTANCE.md): prove the authenticated
Forever contract and scope first in docker-test. Only then add persistent,
revision-scoped report ownership, permissions and privacy revocation,
quota-budgeted background refresh and registry/portal integration, with real
local-cache/ACL/upgrade/live acceptance. No issue closure or activation from
this fixture work. All pre-existing activation and release gates stay in force.
