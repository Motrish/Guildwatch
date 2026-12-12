# Guildwatch · Battle.net-only authentication

## Battle.net setup and migration
Create a Blizzard OAuth application at https://develop.battle.net/ and register the exact redirect URI `https://YOUR-HOST/account/battlenet/callback`. For a new installation run Compose and `docker compose exec guildsync python app.py setup-token`. Open /setup via your public HTTPS address, enter the setup code, guild information, Blizzard client ID/secret, and Armory guild slug. The setup validates client credentials, then redirects to Battle.net; the first administrator is created only after the successful callback. Credentials can subsequently be rotated (same client ID) in Control Center. An alternative is setting BLIZZARD_CLIENT_ID, BLIZZARD_CLIENT_SECRET and GUILDWATCH_PUBLIC_ORIGIN in the environment; the previous GUILDWATCH_PASSKEY_ORIGIN is a compatibility alias. GUI settings override the environment. The credentials are stored in the protected SQLite volume, not in the browser or source repository. Protect backups and restrict database/host access.

**Existing deployments:** back up SQLite and configure the public origin and client credentials before upgrading. Existing accounts keep their IDs and roles, but local passwords, TOTP seeds, passkeys, old browser sessions and unbound Blizzard character proofs are removed. A trusted host operator must issue a one-time migration/recovery code for each existing account: `docker compose exec guildsync python app.py bnet-recovery USERNAME`. Give the code privately to the intended user, who opens /recover and completes Battle.net authentication. The code expires after 15 minutes. No account is matched by BattleTag. The operator can generate a new code if needed. Do not deploy before configuring Battle.net and planning the administrator migration. Old backups still contain legacy credentials. The new authentication is not a fallback to local passwords; Blizzard handles its own MFA.

Registration may be open, closed, or limited to confirmed guild members. The last policy requires a fresh authoritative roster and matching character ID and slug. Linked accounts can still authenticate when registration is closed, but private guild content requires membership. Automatic membership expires within twelve hours; a successful roster refresh revokes removed members. Explicit legacy viewer keys/owner permissions remain separate. Character sync failures do not replace cached proofs. A successful account sync automatically associates matched characters, and the user may select a main among their verified characters. Configured rank numbers grant the existing delegated calendar or character-claim management permissions; no automatic platform administrator or guild owner privileges. Battle.net access and refresh tokens are not stored. EU/US profile integration is supported; other regions do not receive automatic membership until supported.

No authenticated live Blizzard test is included; CI uses mocks. The Forever-specific APIs are based on community-documented endpoints. The native calendar is managed by Guildwatch rather than the Blizzard API.


## New installation

Start the server behind HTTPS and generate the one-time setup code.

```bash
docker compose up -d --build
docker compose exec guildsync python app.py setup-token
```

Open `/setup` on your own host. Select the guild, region, ruleset and faction and authenticate the administrator using Battle.net. The guild name is public on the sign-in page. Guild content starts private. This installation manages one guild. Desktop uploads, GInvite sync and upload key creation are disabled. Guild administrators can create, edit and delete native events from the calendar list or create them from the month view. Events use the configured guild time zone, support raid/dungeon/community/other categories and retain the existing visibility and ICS controls. Ambiguous or nonexistent DST times are rejected. Concurrent edits are protected by a revision check. Native events reuse the snapshot storage format for compatibility with existing calendar consumers; legacy events are not editable and remain intact. Members with an active viewer key, guild owners and administrators can respond to upcoming visible events using a confirmed character. Each account occupies at most one slot per event. Changing character replaces the previous response. Only accepted signups count toward attendance.

Administrators can open the Control Center at `/admin` from the dashboard. Choose a palette, public welcome message and registration policy. Upload a PNG, JPEG or WebP logo (up to 1 MiB and 2048 pixels per side) for the header and favicon. Reset restores the default branding. Closing registration preserves existing accounts.

## Module controls

On single-guild installations, administrators can enable or disable event responses, the dashboard calendar, Discord, community news, groups, loot and wishlists under `/admin#modules`. All start enabled. Module availability is separate from guild visibility and channel configuration. Disabling a feature preserves its data and previous permissions. Disabling event responses freezes current answers. Disabling the dashboard calendar hides the widget without changing feeds or events.

Run the server and Discord bot from the same version. Disabled Discord integrations stop processing new requests and updates. Previously posted messages remain on Discord. Disabling loot also suppresses loot notifications independently of other Discord features.

## Guild roles

On single-guild installations, the guild owner and platform administrators can open **Rollen** from the guild menu. They can assign one role per member with an active viewer key. The default **Mitglied** role retains ordinary member access. **Offizier** can manage character claims. **Raidleitung** can create, edit, hide and delete web events and see their participant details in the calendar. Guild settings, keys and role assignments require guild ownership or platform administration. Platform settings require a platform administrator.

Revoking a viewer key removes delegated roles for users still using that key. Assignments are recorded in the existing security audit log.

## Existing installations

Back up the SQLite volume before upgrading. Existing guilds retain their previous access and sync behavior pending migration. Instructions below concerning upload clients and multiple guilds apply only to legacy installations.

If using a trusted reverse proxy set GUILDSYNC_TRUST_PROXY=1 in .env and recreate the container. Ensure only the trusted proxy can reach port 8080 and that it overwrites forwarded headers. HTTPS is required for session cookies. Redact private ICS paths from proxy access logs. Do not expose the database.

## Calendar
Enable subscriptions in guild settings. Copy the .ics URL to Google Calendar (Other calendars > From URL), Outlook or Apple Calendar. Personal feeds filter by selected character, not verified character ownership. They require login and visible names/statuses, and honor membership revocation. Feeds use the guild time zone, default Europe/Berlin; no end time is fabricated. External calendar providers control refresh timing and can retain previously downloaded data.

## Security
Owners manage approved guilds; platform administrators approve claims. Keys are scoped, hashed and separately revocable. Upload keys grant no read or admin privileges. Passwords are hashed; CSRF and secure cookies protect browser routes. Key holders can still forge local exports. Do not distribute upload keys to untrusted users. Password reset without current password and email verification are not implemented. This is a staging version; test before public rollout.

## Ginvite integration
The desktop client can optionally upload an allow-listed character directory to POST /api/v1/sync/ginvite using its guild-scoped upload key. The server validates the guild, source timestamp, names, levels, roles and specializations, and discards all other fields. This is separate from the calendar snapshot. The directory is initially visible only to the guild owner and platform administrator. Enable the separate Ginvite visibility setting to show it to users permitted to view the guild calendar. If the guild is public this includes anonymous users. To stop further imports, disable the option in each uploader (or revoke its upload key), then delete imported data in guild settings. Ginvite data is cached and may be incomplete.

`python -m unittest discover -s tests` runs integration tests.

## Recipes & professions
The current desktop client decodes Ginvite records.K profession entries, skill levels and base36 spell/item pairs. Uploads are merged by character and record timestamp; older clients cannot erase recipe data. The recipe directory is private by default, with a separate guild setting to enable visibility. Filter by German/English recipe name, spell/item ID, profession or crafter. The server fetches the public German recipe catalog from Umbral Market at most daily when the recipe page is viewed; no character names or guild data are transmitted to that provider. If unavailable, cached names or ID fallbacks remain usable. Exact spell/product matches are required. The catalog is credited on the page. Unknown IDs are not guessed. Data is cached, not a confirmed current guild roster.

## 0.4 – Ginvite-oriented portal
The crafting page uses a compact two-column layout inspired by the documented Ginvite "Wer kann es herstellen?" view: searchable recipe results, expandable crafters, profession overview and skill bars. Item names, qualities and icon filenames are cached from the public Umbral Market Forever item catalog, then validated WoW JPEGs are downloaded on demand from the icon CDN and stored in the database volume under wow-icons/. Class and profession icons use fixed allowlists. Missing items and failed icon downloads have safe fallbacks; no raw client assets are redistributed in the repository. No guild names or character data are sent to the catalog provider.

New overview, month calendar, community, saved group plans, loot and wishlist pages. The additional desktop Ginvite views option imports only selected fields from guilds[].news and records.P/L/W. Retired onboarding, achievements and member activity views are no longer accessible or imported; legacy uploads containing those fields are accepted but the retired fields are ignored. Previously stored data is retained. Each active module has a separate visibility toggle and deletion control, private by default. Existing event, roster and recipe permissions are retained. The module data is a cached read-only view, not live online status, group matching, in-game invites, personal goal tracking, loot council, or officer actions. Unknown Ginvite fields and private profiles are intentionally not interpreted. To stop further uploads, disable the extra-view option in each uploader or revoke its upload key before deleting stored data.

Update server before client: git pull && docker compose up -d --build. Existing SQLite data is retained. The exact Ginvite source code and full screenshots were not available during this implementation; the layout uses the documented feature descriptions and observed SavedVariables structure rather than copying the original GUI.

## Optional Discord integration

One application/bot for the platform. Create it at https://discord.com/developers/applications and install it on the guild Discord server with bot and applications.commands scopes. Give the bot View Channel, Send Messages, Embed Links and Read Message History permissions in the desired text channels. Administrator permission is not required. Enable Developer Mode in Discord to copy server and channel IDs. For free-text questions also enable Message Content Intent in the Developer Portal (subject to Discord approval requirements for larger apps). The /rezept slash command works without Message Content Intent.

In the server's .env (do not commit or expose it):

```dotenv
DISCORD_BOT_TOKEN=your-discord-bot-token
DISCORD_MESSAGE_CONTENT=1
GUILDSYNC_PUBLIC_URL=https://guildsync.motrish.de
```

```bash
git pull
docker compose --profile discord up -d --build
docker compose logs -f discord-bot
```

The optional profile runs exactly one bot process, sharing the persistent calendar volume. Do not start multiple replicas. Without the profile, the website continues operating without a Discord token. In guild settings, a platform administrator assigns the Discord server ID. The guild owner then enters news, raid and recipe text-channel IDs and explicitly activates the integration and desired news types. The bot checks that each channel is on the assigned Discord server. Discord membership and channel permissions are separate from Guildwatch web visibility. Only select trusted channels: enabled news shares loot and character names, enabled roster display shares event participants, and recipe queries return crafter names. No web login credentials or upload keys are sent to Discord.

News establishes a baseline on the first scan, without replaying existing events or loot. Subsequent new records are posted once under normal operation. Discord delivery and database acknowledgement are not atomic; a process crash immediately after posting may repeat a news post. Raid messages are read-only embeds; up to 25 upcoming visible events are maintained, with edits in place when data changes. Removed, hidden or disabled event posts are deleted if the bot still has access. Historical news is not recalled. No signup buttons or native calendar writes. Large rosters are truncated in the embeds. Bot checks snapshots every 30 seconds; actual freshness depends on WoW writing SavedVariables and the uploader completing a sync.

Use /rezept suche:Arkanitbarren, or in the configured channel ask "Wer kann Arkanitbarren?" / "Wer stellt Runenstofftasche her?". A local regex and fuzzy name matcher searches cached recipe/item names and IDs, with a per-user cooldown. No LLM service, no chat archive, no raw message forwarding. Results only come from the mapped WoW guild. On native installations recipe search uses names from the cached Blizzard profession profiles. Legacy installations use the catalog and GInvite data.

Main/twink relationships come from Ginvite records.M.m and the separately timestamped records.B links. Guild roster rows nest twinks under known mains; unresolved or cyclic links remain separate. Raid roles are read from records.M.ro (T/H/D, including combinations), never guessed from class. Character class icons are shown where class metadata is available. Event role visibility is separately configurable. Existing character exports gain the new fields even when their snapshot timestamp is unchanged.

## Automatic server updates (Linux/systemd Docker host)

Install the updater once in a **root-owned production checkout** of the public GitHub repository, on branch main. Requires systemd, git, Docker Compose, Python 3 and flock (util-linux). The web service and, if desired, the Discord service must already be deployed. Do not mount the Docker socket inside the web application.

```bash
cd Guildwatch_Server
git pull --ff-only
docker compose --profile discord up -d --build
sudo bash scripts/install-auto-update.sh
```

Omit `--profile discord` if you do not use the bot. The timer checks GitHub every two minutes and only deploys the current fast-forward main commit after its push-triggered Server CI run succeeds. It preserves .env, Docker volumes and the running/disabled state of the optional Discord service. Before deploying it stores a consistent SQLite online backup (permissions 0600) in /var/lib/guildsync-auto-update/backups/. Recent backups are kept for at least 14 days; retain independent off-host backups as well. The updater builds images before recreating the services, then verifies /health and running container state. On failure it restores the prior checkout and image tags and blocks that failed commit until a new commit arrives. It does not roll back database writes or automatically reverse schema changes. The bot's live Discord authentication is not verified by the health check. Do not perform concurrent manual Git operations/deployments while the timer is active.

```bash
systemctl list-timers guildsync-auto-update.timer
journalctl -u guildsync-auto-update.service -f
# Run a check now:
sudo systemctl start guildsync-auto-update.service
# Disable automatic deployment:
sudo systemctl disable --now guildsync-auto-update.timer
# Retry a previously failed commit after resolving its cause:
sudo rm -f /var/lib/guildsync-auto-update/failed
sudo systemctl start guildsync-auto-update.service
```

The updater uses outbound GitHub access, no webhook, no GitHub credentials and no privileged updater inside Docker. Only trusted maintainers should have write access to main: a successful CI build is not a security review. A host interruption during deployment or a failed rollback can require manual recovery. The mock-host tests exercise CI gating, backups and rollback decisions, not a real Docker production deployment.

## Rebranding and domain migration
Guildwatch is the public name. Existing `guildsync` Compose service names, environment variables, SQLite data, calendar UIDs and host updater state are intentionally retained. Do not rename the production checkout directory or Compose project without a separate volume migration. Update the existing checkout remote using `git remote set-url origin https://github.com/Motrish/Guildwatch_Server.git`. The updated updater also accepts legacy origin URLs. Keep the existing HTTPS address until the new domain and TLS are configured; set `GUILDSYNC_PUBLIC_URL` to the new public URL only after it is live. Keep the old URL available for existing clients and subscriptions. Discord application display name and avatar are managed in the Discord Developer Portal.

Discord loot embeds now link to the German Forever Wowhead item page and show the recipient, item quality, cached tooltip stats and a rendered PNG tooltip when Attach Files is permitted. The bot automatically provisions nine reusable application emojis from the same class icon source as the portal. Missing icons or class metadata fall back to text; no server emoji management permission is required. Existing loot posts are not replayed.


The health endpoint verifies that the SQLite database and required tables are readable before reporting success. Discord raid posts are reconciled on startup and at least every ten minutes while configured: if a tracked message was deleted, the bot recreates it even when the event itself did not change. Loot attachments are closed even when sending fails or permissions change.


## Security update / migration

Browser authentication is Battle.net only; see migration above. Security logs remain available.

API limits: 600 requests/min/IP, 60/min/upload key, 12 writes/min/key, 60 writes/min/guild, 64 MiB uploaded/guild/UTC day, 16 MiB persisted imported data/guild and at most 5,000 crafter records. Existing over-quota data is not deleted. A rejected upload rolls back its changes. Discord lookup queue: 16 pending globally and 12 lookups/min/guild, at most three new event and three loot messages per guild per polling cycle; unsent entries are retried from the stored snapshot while present.

The containers now use read-only root filesystems, drop Linux capabilities, prohibit privilege escalation, limit CPU/memory/PIDs and use an isolated temporary filesystem. For compatibility the existing published port is preserved. Set `GUILDWATCH_BIND_ADDRESS=127.0.0.1` for a host-local reverse proxy, or use a restricted private interface/network for a remote reverse proxy; block external access to port 8080. Set `GUILDWATCH_TRUSTED_HOSTS=guildsync.motrish.de,guild.watch,127.0.0.1,localhost` to match actual hostnames including internal health probes. Enable proxy trust only behind a trusted proxy that overwrites forwarding headers. Keep database and backups private. Calendar URL tokens should be redacted in upstream proxy access logs.

### Signed automatic updates (mandatory after security upgrade)

The first hardened server/client version must be installed from a separately trusted checkout or artifact. Stop the old updater before this one-time transition. The new server updater requires BOTH successful push CI and a detached RSA/SHA-256 approval signature for the exact commit. The desktop updater requires a detached RSA/SHA-256 signature binding repository, release tag, asset filename and content hash. No private signing key is stored in GitHub or shipped to clients.

On a separate trusted signing workstation (not the Docker host or repository), create the signing key:

```bash
umask 077
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:3072 -aes-256-cbc -out guildwatch-signing-private.pem
openssl pkey -in guildwatch-signing-private.pem -pubout -out guildwatch-update-public.pem
```

Transfer only the public key independently to the root-owned server state directory as `/var/lib/guildsync-auto-update/update-public.pem` (root:root, 0644; parent 0700) and each Windows user's `%LOCALAPPDATA%/Guildsync/update-public.pem`. Verify its fingerprint out of band. Keep the encrypted private key offline. After reviewing the exact artifact/commit and confirming CI, use the trusted copy of `scripts/sign-release.sh PRIVATE_PEM Server COMMIT_SHA` or `scripts/sign-release.sh PRIVATE_PEM Sync|Addon AUTO_RELEASE_TAG` on the signing workstation with authenticated gh CLI. Do not sign an unreviewed download. The script uploads only the detached signature, never the private key. The deployed updater automatically checks and installs approved versions; unsigned releases are not installed. Signing is a manual independent approval, not a fully automated signing service. Key rotation requires independent redistribution of the new public key. If the key or GitHub account is compromised, disable auto-updates immediately and rotate trust manually.

The server checks current main, so approve the latest successful main commit, not a stale commit. The original server updater cannot verify signatures; disable it before bootstrapping the security version. Review and manually install the initial hardened desktop binary; an older updater cannot enforce signatures either.

GitHub's dependency-review API is not enabled/available for this repository (HTTP 403 on the first run). The strict pip-audit check of the resolved production dependency graph remains a mandatory CI gate instead. The security update upgrades Flask and Pillow following the initial vulnerability scan.

Web and Discord bot containers use separate bridge networks with outbound connectivity; only the web service publishes a port. Logs are rotated. CI starts a hardened container and checks health, non-root UID and read-only root filesystem. SQLite connections close deterministically on leaving a transaction context.


## Character profiles and personal calendars

Profiles are reachable from the roster and honor roster, recipe, loot and wishlist visibility. A guild member (owner or active viewer-key membership) can request a main and the current known twinks. The guild owner/administrator must independently confirm the request in Character Assignments; no claim is automatically approved. A changed group requires a new request. Each character has at most one account association per guild. Ownership transfer clears claims and pending requests. Revoked membership immediately removes claimed characters from account calendars.

My Characters lists verified links, an upcoming event list with the same filters and provides revocable account-wide ICS subscriptions (all invitations or only available/accepted, confirmed or signed-up status 1/3/6). The calendar includes only upcoming non-hidden events for assigned characters, deduplicated by guild/event ID, and respects calendar, name and status visibility. It does not expose other participants. Google Calendar can subscribe using the private URL. Older character-filter URLs remain valid under their previous visibility rules for compatibility; the new UI no longer offers them.

Optional Armory: create a Blizzard developer API client and set `BLIZZARD_CLIENT_ID` and `BLIZZARD_CLIENT_SECRET` in the server's .env. The server uses client-credentials OAuth and the fixed EU/US profile-forever equipment endpoint, no redirects and bounded responses. A cache reserves refreshes across workers; successful data is cached six hours, missing data is retried after fifteen minutes. The API format is not officially stable for Forever; live credentials and a real character are required to validate it. Missing or unsupported gear is shown as unavailable, never invented. No credentials enter the browser or Discord bot.

Armory troubleshooting: `docker compose logs -f guildsync` shows OAuth/equipment HTTP status and validation failures without logging tokens, URLs, credential values or response bodies. Forever's separate name/surname fields are supported. Missing credentials and unsupported realm identities are reported. Gunicorn's optional control socket is disabled to keep the root filesystem read-only. Failed Armory requests retain the existing retry interval (15 minutes).


## Armory 2.0

Character profiles now have separate lazily loaded sections with six-hour caches (stale data may be shown for up to seven days). In guild settings, the guild leader can enable individual sections (including gear) for visitors with roster access. Profession visibility also applies; own approved characters can see their own Blizzard sections when they have roster access. Gear history is available only to guild management or claimed characters; it captures gear on profile visits, one snapshot per UTC day for up to 90 days, with global limits. Background updates cover professions; the other character sections refresh on profile visits. Missing values are not fabricated. Talent groups use numeric specialization IDs and Blizzard's static talent-tree index and node positions; when static layouts are unavailable learned talents remain visible. Blizzard recipe lists are also searchable from cached character profession data on the guild recipe page when both profession-section and recipe visibility permit it, without treating recipe IDs as spell IDs. Character-value snapshots are recorded on authorized statistics visits.

Battle.net login and character verification use the same callback; see setup above.

In guild settings enable Blizzard member sync and enter the guild slug from the official Armory. The roster refreshes on authorized profile/roster visits at most every six hours, validates guild name, ruleset and faction, and uses the confirmed roster as the current displayed membership list while preserving existing Ginvite records and their metadata. A mismatched or unavailable response is ignored. Render URLs are restricted to Blizzard's exact Forever render host/path; other upstream links are never followed. Existing addon and desktop synchronization are unchanged.

Completed quests use the separately verified `/quests/completed` endpoint and share quest visibility. The active quest endpoint does not imply a zero completed count when it only contains a link.


### Character view refresh

Character names in the guild UI link to the canonical character page when the current viewer may see that roster and the character exists there. Names without a visible profile remain plain text; the change never grants roster access. Mobile taps follow character links; desktop hover retains the character tooltip.

Gear and talent icons use signed, bounded local endpoints for Blizzard's public media API, with item-catalog/fallback icons where available. Character media tries the full-size image, smaller/inset image and portrait in order; an unavailable upstream render is not fabricated. New image URLs are validated against the Blizzard render host. Talent panels use classic tree background art where a known specialization mapping exists. PvP rank badges are local styled indicators, not official rank artwork.

The statistics tab selects class-relevant values, with explicit healing/melee/tank spec hints for hybrids. The profession tab merges Blizzard recipe names and Ginvite recipe/skill data by profession and matching names, retains source labels, and supports searching. Reputation factions are grouped by known Classic faction IDs, with a fallback group. The quest tab loads active and completed quests together, caches static zone metadata from https://gblaku.github.io/wow-forever-kb/api/quests.json (Forever knowledge base, public game data only), and uses Blizzard quest details on hover plus Wowhead links. Unknown zone/quest fields remain unknown. No character data is sent to the quest catalog provider. Achievements, mounts, pets and toys are removed from the character UI and retired cached sections are cleared. New live data formats still require verification on the deployed server.

## Native guild import (Armory)
For a self-hosted site, open Guild settings → Blizzard-Arsenal. The slug is suggested from the configured guild name (lowercase, spaces as hyphens, apostrophes removed); edit it if the official Armory uses another slug. Enable sync and click Import. The importer validates name, ruleset, faction and matching guild IDs before replacing the roster. EU/US are supported. Member names, IDs, class, level and numeric game rank come from Blizzard. Configured rank permissions and verified membership are refreshed; manual roles remain separate. The native site does not fall back to historical GInvite rosters or recipes; legacy installations retain compatibility. The roster timestamp refers to the Blizzard fetch. Subsequent authorized page visits refresh at most every six hours, with a 15-minute failure cooldown; manual refresh has a one-minute cooldown and shares the existing API budget. Failed refreshes preserve the last successful roster for the same configuration for up to seven days. Changing or disabling the slug invalidates its cache, automatic character claims and automatic membership. The Docker web service runs the refresh automatically for the configured single-guild site. It checks the guild roster on the existing six-hour schedule, then fetches up to six profession profiles per minute. Profile refreshes are spread over a 24-hour cycle and use the shared API budget, leaving capacity for interactive Armory requests. The roster import setting also controls the background fetch. The recipe directory shows how many roster characters have cached profession data. The optional Discord bot reads the same cache for recipe queries on native sites. Forever-specific endpoints are community-documented; see https://mhuijskens.com/WoWForever/Api/ .

## Discord account linking
Battle.net remains the sole web login. Enable Discord and assign the Discord server in Guild settings, then run the bot with its existing token and applications.commands installation scope. On that server run `/guildwatch-verknuepfen`. The bot returns an ephemeral, cryptographically random one-time code valid for 10 minutes. Sign into Guildwatch and enter it under Mein Account → Discord. No extra Discord OAuth client or secret is required. Only the code hash is stored while pending. The completed link stores the stable Discord snowflake, username at linking time, Battle.net identity and timestamp; display names never authorize actions. One Discord account per Battle.net identity and vice versa, no silent replacement. Links can be removed from the website or via `/guildwatch-trennen` on an active mapped server. Battle.net recovery deletes the link by foreign-key cascade. Discord linking does not grant guild permissions. Future calendar interactions must resolve the actor using `discord_support.discord_event_user` inside the same transaction as the event write, then validate event state, revision, visibility and character ownership. Discord calendar response buttons are not implemented by this change. Existing Discord posts and commands are unchanged. Rebuild both web and bot containers; slash commands are registered at bot startup. No live Discord interaction was tested during development.
