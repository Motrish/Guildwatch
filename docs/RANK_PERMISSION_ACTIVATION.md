# Rank matrix activation: release gates and recovery (issue #179)

Status: integration merged in PR #180 at eeb28a7; push CI #993 passed
428 tests and all five jobs. Activation is NOT authorized. This preparation
keeps the resolver and both unconditional deployment locks unchanged.
Migration 0006 adds only a scoped prior-policy snapshot table; it does not activate the matrix.

## 1. Read-only host preflight

Use the trusted checkout and the matching running application (all services
must use the same reviewed revision). Verify the signed update and CI as in
[RELEASE](RELEASE.md), Compose project and /health. Do not fetch/deploy
unapproved revisions just to run this report. Confirm the application database
has the migrations expected by that running version.

From the actual checkout, run on the Docker host:

```bash
docker compose ps
docker compose exec -T guildwatch python - < scripts/rank-permission-preflight.py
```

The report runs one repeatable-read, read-only PostgreSQL transaction without
importing the application initializer or making network requests. It contains
counts and rank numbers, not identities, secrets, URLs or token digests. Exit
code 2 indicates a detected blocker or report error; exit 0 only means the
inventory checks completed without those blockers. Neither is authorization.
The CLI inventory previews the initial server template (stored policy if already active), not
unsaved GUI edits. The owner/admin HTTP Migrationsvorschau separately reviews the submitted matrix. Counts of membership, signup grant and delegate losses are
potential policy impacts, not proof of each account's actual raid eligibility.
The complete chosen matrix and its effects still need owner review. Never
publish dumps, .env, raw SQL output containing user records or tokens.

Required additional evidence:
- Working Battle.net login for platform admin and guild owner, independent
  recovery procedure tested, recent authoritative guild roster and account
  proofs (strictly younger than 12 hours; no future timestamps).
- Check account-proof losses and current manual AND automatic raid delegates.
  A roster refresh alone does not refresh each user's Battle.net OAuth proof.
  Have affected users sign in/refresh their own characters; do not extend TTL.
- Map every actual numeric rank including rank 0 when present. New/unmapped
  ranks deny access. The role names themselves grant nothing. Multiple
  characters require the intersection of their grants; selecting a different
  main cannot elevate permissions.
- Compare every final 0/R/W cell with current access. Initial template has
  events_read=R, events_signup=0, event-management writes=0, Discord grants=0
  and selected read grants from legacy visibility. Do not activate it unchanged.
  Give events_signup=W to approved raid participants and narrowly scoped W
  to approved raid managers, with events_read>=R. Read-only features require R;
  use W only where there is an authorized write. Never grant every rank W to
  restore legacy access. Rank-wide grants can affect more accounts than a
  previous individual delegate; record both gains and losses.
- Decide deliberately whether public/anonymous content and shared Discord
  publication are to be discontinued or replaced before cutover. No automatic
  rank-to-channel mapping exists. The existing fail-closed behavior is not a
  compatibility mode.

## 2. Effects of first successful save

Revision 1 is the policy switch. The additive migration does not itself switch
policy. The old role and key records remain stored. Legacy individual raid
delegation and automatic calendar-rank grants no longer grant mapped rights.
Legacy member-only invitation keys can still grant membership but cannot
replace rank proof. The old assignment endpoint rejects writes while active.
Owner/platform admin remain separately authorized; account privacy, credentials,
ownership, timezone and global module switches are not delegated through rank
grants. Existing events, raid signups and other business data are not deleted.

- Web/API: rank-unbound readers lose protected access, even if the guild was
  public. Personal signups need events_read and events_signup=W, verified
  ownership and normal event checks. Profile/quest and wishlist policy applies
  additional identity and section checks; own-account privacy stays separate.
- ICS: public and shared guild calendar feeds return 404 after activation;
  creating/rotating shared calendar keys is blocked. Existing keys are not
  deleted. Personal guild and account calendars still recheck rank, character
  and existing visibility rules; results may disappear. Client caches cannot
  be remotely recalled.
- Discord: public news, raid boards, public recipe responses and public
  reminders stop. The bot attempts to delete tracked raid boards; missing
  permissions or API errors can leave old messages. Historical news/messages
  are not reliably recalled. Old raid-board interactions are not a substitute
  for verified account and rank authorization. /rezept remains ephemeral for
  linked, permitted accounts; personal DM reminders require events_read and
  discord_reminders plus consent and current signup. Rank/nickname sync are
  separately configured. If an unattended public event board is operationally essential,
  its loss must be explicitly accepted or an additional audience design reviewed.
  The private interactive replacement below does not publish to shared channels.

## 3. Software gates BEFORE unlocking

Both save and rollback handlers deliberately return HTTP 409 unconditionally.
The GUI also disables both confirmation actions. The preparation adds an
owner/admin CSRF-protected review page; it issues a signed five-minute proof
bound to the exact matrix, current authorization inputs, actor/session, guild,
operation and revision. The isolated service verifies the proof, confirmation
and current context under the shared write lock before mutation. Revisions
advance on both save and rollback. A successful mutation invalidates its proof.
No external calls are made while holding the database lock.

Implemented preparation:
- The review service validates exactly one confirmation and a single signed
  proof for the precise submitted matrix, actor/session, guild, operation and
  current revision. The proof expires after five minutes. A change to the
  hashed authorization inputs or effective grants requires a new review.
- The owner/admin preview compares aggregate permission gates before and
  after, including manual and automatic raid delegates, missing rank proof,
  read/write access to settings and external sharing counts. It does not
  predict individual event eligibility, live OAuth, or external delivery.
- A single prior-policy snapshot is saved atomically with a reviewed change.
  Rollback increases the revision and consumes the snapshot. Initial activation
  rolls forward to deny all nonprivileged rank grants; subsequent changes can
  restore the previous rank policy, with new ranks denied. Neither path resets
  revision to zero or restores anonymous publication. Existing events, signups,
  keys and roles are left intact. Both operations are tested only against
  isolated PostgreSQL schemas.
- If the roster is missing, disabled, stale, future-dated or malformed, a
  reviewed rollback instead produces an all-zero matrix for every stored
  and known rank. This is emergency containment, not restoration of the
  previous grants. The actor/session, platform-admin prerequisite, exact
  revision, signed confirmation, context recheck and single-use prior
  snapshot still apply. The proof becomes stale if the roster recovers.
  After containment a refreshed roster does not restore access; a new
  reviewed matrix is necessary. A missing snapshot remains a blocker.
  The preview explicitly labels currently provable rights only.
- Keep both unconditional HTTP 409 locks and disabled confirmation controls.
  Separate explicit authorization, reviewed PR, current main and full green
  CI are required before unlocking. Actual activation also requires the
  target-host evidence, recovery rehearsal, external-publication decision and
  separately approved signed deployment. An activated policy is a runtime
  change, not the same as making the code available.

## 4. Backup, rehearsal and rollout

Follow [OPERATIONS](OPERATIONS.md) and [POSTGRESQL](POSTGRESQL.md). Verify
target-host backup/recovery status and actual restoration on an isolated
environment. Repository fixture CI is not evidence that a specific host's
backup is restorable. Before the approved cutover quiesce all writes and
coordinate the signed updater; make a fresh verified pre-activation archive
and protect the matching secrets, .env, assets, Compose and proxy config.
For the database-only rehearsal, the documented commands are:

```bash
install -d -m 0700 /var/backups/guildwatch
archive=$(bash scripts/backup-postgres.sh /var/backups/guildwatch) || exit 1
bash scripts/rehearse-postgres-restore.sh "$archive" || exit 1
```

Run only on the correct host/project, with sufficient disk space and approved
operational window. The rehearsal restores into a disposable isolated container;
it does not restore production. Rehearse the full application with matching
configuration and isolated credentials/network, not a clone connected to
production Discord or OAuth endpoints. Keep encrypted off-host copies.

At the later authorized cutover, use the reviewed matrix and confirmation in
the actual GUI, not direct SQL or ad hoc database calls. Verify representative
owner/admin, raid lead, member, lower-rank alt, outsider and revoked/stale
accounts across calendar, signup, Armory, loot, recipes, tracker, wishlist,
Discord and ICS. Monitor /health, worker and Discord diagnostics; verify denied
paths as well as allowed ones. Document data/privacy and external side effects.
Stop rollout on any unexpected access, lockout, 5xx or loss of critical raid
operations.

## 5. Recovery decision tree

Before first save, keep the activation lock: no policy data needs undoing.
After first save, stopping further editing or redeploying a locked build does
NOT turn off the active revision; authorization still reads it. Do not
delete revision rows or reset them to zero in production. That can revive
legacy roles/keys and stale forms, and remove the fail-closed publication gate.
A pre-0005 binary may also refuse the newer schema history. Never remove
migration markers to force a downgrade.

Preferred: a tested, narrowly scoped forward repair/rollback that preserves
events, signups and other post-activation writes, with legacy grants and shared
publication held closed until reviewed. A scoped forward recovery service and locked review route are implemented.
For the first activation the rollback is a deny-all rank policy, not a return
to legacy; for later edits it restores the prior rank policy with new ranks
denied. It consumes the single previous-policy snapshot and advances the
revision. Both mutation routes remain locked pending a separately authorized
release and target-host rehearsal. If emergency recovery is necessary before the rollback route is separately authorized, stop affected
external publishing, isolate affected access, preserve a current forensic/repair
backup and follow an explicitly approved restore plan. Restore the verified
pre-activation archive into a NEW isolated project first with matching version,
secrets and config; validate before switching. Full database restoration may
lose every write since the backup, including revocations and security changes.
Reconcile those changes and invalidate/revoke affected sessions, links and
delegations before exposing a restored instance. Never restore blindly over the
live volume. Historical Discord messages and external caches cannot be undone.

**GO/NO-GO:** NO-GO until software gates, exact-matrix review, target-host
preflight, recovery rehearsal, external-publication decision and explicit
activation authorization have all been recorded. No production deployment or
activation is performed by this preparation.


## Account-bound alternatives to shared publication

- After a separately authorized activation, linked members with effective
  `events_read` can create **Alle sichtbaren Gildentermine** under My Characters.
  The new private ICS link is bound to the account and current site guild,
  checks current permissions at every fetch, excludes hidden events, and is
  independently revocable. It does not expose participant lists or upgrade any
  existing shared key. A rank denial, removed identity, disabled calendar,
  changed site guild or token revocation denies access. As with all bearer
  URLs, keep the link private; previously downloaded events cannot be recalled.
- `/guildwatch-raids` is a private (ephemeral) Discord slash command, bound to
  the configured server and current linked Guildwatch account. It checks
  membership and current raid-read permission, excludes hidden events, and
  returns up to eight upcoming titles and dates plus the authenticated website
  link. With active policy, effective events_read and events_signup=W,
  current character proofs and an enabled signup module, its private event
  picker opens the existing character/spec/status dialog for eligible native
  events. A separate single-use 180-second ticket binds the actor, server,
  guild, event revision and policy revision. Submission rechecks linkage,
  membership, proof, visibility, deadline, character ownership, spec and
  capacity under the shared write lock. Existing responses can be withdrawn
  privately. Imported events are read-only. Guests and unbound audiences
  receive no private signup permission. Existing guest reservations can only
  be adopted on account linking when current rank read/write grants and
  verified character ownership allow the signup; otherwise they are withdrawn. No participant list is disclosed.
  The previous public board remains disabled with active policy.
- Public Discord posts and shared/public ICS remain fail-closed under active
  rank policy. Public news and unattended board publication are not restored.
  The operator must explicitly accept these differences or review an additional
  audience authorization design before activation. Neither deployment lock is
  removed by these compatibility alternatives.

## Follow-up verification scope

All ICS responses now use private, no-store, including public/shared legacy
feeds and account all/accepted feeds, to discourage intermediaries from
retaining policy-sensitive content. Clients may retain historical copies.
Regression coverage checks all/accepted, account-bound guild, character,
shared and public modes, hidden events, stale roster, calendar disablement,
rank revocation and individual token revocation. Live Discord interaction,
client cache behavior and target-host rehearsal still require authorized
operator evidence. Both HTTP 409 locks and disabled GUI actions remain.
