# Legacy access inventory and migration gate (#79)

Current access paths (portal.py, bnet_auth.py, discord_support.py, raid_signup.py):
- Authenticated platform admins and guild owners retain explicit management authority. Public/unlisted approved guild pages remain publicly readable; private guild pages use member_of.
- member_of checks approved guild, current automatic Battle.net access, owner or a members row joined to a nonrevoked viewer key of the same guild. auto_access requires an enabled roster, unexpired grant and roster fetch within twelve hours.
- has_guild_permission checks admin/owner first, then current site, membership, configured Battle.net ranks or explicitly delegated role. Calendar and character management permissions are separate.
- /join requires a session and a valid approved-guild viewer key, rechecked inside the write transaction. Key revocation removes delegated roles associated with that key and marks the key revoked. Upload keys remain retired.
- Discord account mapping uses stable linked Battle.net identity, configured server, current module and link_member. Discord membership alone is not guild access. Shared signup service also checks event visibility, revision and deadline.
- Public ICS uses public/unlisted approved guild and calendar visibility; private ICS uses a distinct calendar key, not viewer key. Legacy personal feeds recheck visibility and membership. Account feeds are separately revocable.
- Legacy manual character links are archived by authentication migration; they are not a replacement for verified Battle.net proof.

Threats: stolen viewer key, stale roster grants, cross-guild key association, role persistence after revocation, linked Discord account without current guild access, bearer ICS disclosure. Retain hashed keys, server-side checks, explicit revocation, scoped roles and separate calendar credentials. A user with independent valid Battle.net access may still have access after viewer-key revocation; that is intentional.

Migration proposal: inventory counts of active legacy-only memberships, overlapping verified memberships and delegated roles without exporting token digests or names. Verify real membership and obtain operator decisions for exceptions before disabling viewer-key creation/redemption or migrating roles. Do not silently elevate, revoke or delete any user. Test with disposable data on isolated host, record #34/#37 acceptance, obtain explicit approval before removal. Current policy remains unchanged; rollback is retaining the existing paths.
