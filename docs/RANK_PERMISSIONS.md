# Rank permissions rollout

The additive schema does not activate rank policies on upgrade. The owner reviews the initial matrix and explicitly confirms activation. Existing user-specific roles are retained in storage for audit, but do not override explicit rank permissions. Rankless accounts no longer receive ranked access after activation; migrate them to a verified guild character before switching. The preview reports legacy raid delegates missing from the initial matrix. Review each such account and do not grant an entire rank privileges merely to preserve one account's old delegation.

Unauthenticated public and shared-token ICS feeds cannot enforce per-user rank checks; they stop after activation. Existing account-bound feeds revalidate membership and rank on retrieval. Previously downloaded data cannot be recalled.

Discord shared channels cannot enforce per-user rank checks. Once active, tracked raid boards are removed by synchronization, new shared calendar/loot/reminder posts stop, and recipe slash commands require an authenticated linked guild member and return ephemeral results. Existing external copies and historic posts may remain; review channel history before enabling the policy.

Warcraft Logs currently only implements a platform-admin credential test/configuration endpoint, not guild report browsing. Do not delegate OAuth secrets or platform settings to guild ranks. Guild ownership, identity-source configuration, key issuance and rank policy administration remain separate privileged operations.

Rollout limitations: legacy migration parity is not automatic. Review live Discord channel history and verify Battle.net roster synchronization before activating the policy. Guest adoption after activation requires both current signup permission and a fresh proof of the specific character.

## Authoritative ranks

Active policies resolve fresh official roster entries against Battle.net identity, account character ID, region, realm slug and verified character claims. Cached legacy minimum-rank access is not used. For multiple verified guild characters, every current rank must permit the action; choosing a different main cannot elevate permissions. An invalid selected main fails closed until corrected. This conservative intersection policy may reduce privileges for officers with lower-ranked alts; owner and platform administrator authority remains separate.

## Delegated module visibility and migration

The module visibility page is separately authorized: R reads flags, W changes them. It never grants access to keys, rank policy or identity settings. Module visibility is a ceiling for non-owner roster, recipe and loot access; enabling a flag does not grant a missing rank permission. Initial migration does not copy legacy raid management or signup grants to whole ranks, and Discord permissions start denied. Owners must explicitly review and enable these grants. Personal ICS checks the specific character against fresh account and roster proofs, not merely a historical claim.

Public, shared-token and character-bound ICS authorization and event projection use the same read transaction. Matrix writes claim the expected revision using a conditional update (or conflict-safe initial insert) before replacing cells; the enclosing transaction commits the revision and values together.

## Concurrency regression coverage

Independent SQLite writer transactions and isolated native PostgreSQL connections exercise competing first activation, competing revision updates and rollback of both cells and revision. PostgreSQL coverage uses a test-only parameter bridge and does not enable the application PostgreSQL backend. Account and character ICS revocation tests coordinate a reader and writer using events rather than sleep; an already authorized snapshot may finish, but a new request after committed revocation must fail. Account calendar token lookup and projection now share the same transaction.
