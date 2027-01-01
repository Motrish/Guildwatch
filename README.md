# Guildwatch · Battle.net-only authentication

Development plan and release acceptance criteria: [ROADMAP.md](ROADMAP.md).
Merge policy and required checks: [docs/MERGE_POLICY.md](docs/MERGE_POLICY.md).

## Operator guides

- [Installation and HTTPS](docs/INSTALLATION.md)
- [Configuration and integrations](docs/CONFIGURATION.md)
- [Operations and updates](docs/OPERATIONS.md)
- [PostgreSQL setup and tests](docs/POSTGRESQL.md)
- [Live QA: non-destructive automated checks](docs/LIVE_QA.md)
- [Privacy](docs/PRIVACY.md) · [Recurring raids](docs/RAID_SERIES.md)

## Battle.net setup
Create a Blizzard OAuth application at https://develop.battle.net/ and register the exact redirect URI `https://YOUR-HOST/account/battlenet/callback`. For a new installation run Compose and `docker compose exec guildwatch python app.py setup-token`. Open /setup via your public HTTPS address, enter the setup code, guild information, Blizzard client ID/secret, and Armory guild slug. The setup validates client credentials, then redirects to Battle.net; the first administrator is created only after the successful callback. Credentials can subsequently be rotated (same client ID) in Settings → Battle.net & Blizzard API (`/settings/admin/blizzard`). An alternative is setting BLIZZARD_CLIENT_ID, BLIZZARD_CLIENT_SECRET and GUILDWATCH_PUBLIC_ORIGIN in the environment; the previous GUILDWATCH_PASSKEY_ORIGIN is a compatibility alias. GUI settings override the environment. The credentials are stored in the protected PostgreSQL database, not in the browser or source repository. Protect backups and restrict database/host access.

Guildwatch accounts are tied to the original Battle.net identity. Operator-issued account recovery and identity reassignment are no longer supported. Recover access to the original account through Battle.net. Upgrades invalidate outstanding Guildwatch recovery codes and pending recovery flows without modifying existing user accounts or roles.

Registration may be open, closed, or limited to confirmed guild members. The last policy requires a fresh authoritative roster and matching character ID and slug. Linked accounts can still authenticate when registration is closed, but private guild content requires membership. Automatic membership expires within twelve hours; a successful roster refresh revokes removed members. Explicit legacy viewer keys/owner permissions remain separate. Character sync failures do not replace cached proofs. A successful account sync automatically associates matched characters, and the user may select a main among their verified characters. Configured rank numbers grant the existing delegated calendar or character-claim management permissions; no automatic platform administrator or guild owner privileges. Battle.net access and refresh tokens are not stored. EU/US profile integration is supported; other regions do not receive automatic membership until supported.

No authenticated live Blizzard test is included; CI uses mocks. The Forever-specific APIs are based on community-documented endpoints. The native calendar is managed by Guildwatch rather than the Blizzard API.


## New installation

Start the server behind HTTPS and generate the one-time setup code.

```bash
docker compose up -d --build
docker compose exec guildwatch python app.py setup-token
```

Open `/setup` on your own host. Select the guild, region, ruleset and faction and authenticate the administrator using Battle.net. The guild name is public on the sign-in page. Guild content starts private. This installation manages one guild. Guild administrators can create, edit and delete native events from the calendar list or create them from the month view. Events use the configured guild time zone, support raid/dungeon/community/other categories and retain the existing visibility and ICS controls. Ambiguous or nonexistent DST times are rejected. Concurrent edits are protected by a revision check. Native events reuse the snapshot storage format for compatibility with existing calendar consumers; legacy events are not editable and remain intact. Members with an active viewer key, guild owners and administrators can respond to upcoming visible events using a confirmed character. Each account occupies at most one slot per event. Changing character replaces the previous response. Only accepted signups count toward attendance.

Administrators can open the Portal & Design settings at `/settings/admin/appearance` from the dashboard; `/admin` remains a compatibility redirect. Choose a palette, public welcome message and registration policy. Upload a PNG, JPEG or WebP logo (up to 1 MiB and 2048 pixels per side) for the header and favicon. Reset restores the default branding. Closing registration preserves existing accounts.

## Module controls

On single-guild installations, administrators can enable or disable event responses, the dashboard calendar, Discord and loot under `/admin#modules`. All start enabled. Module availability is separate from guild visibility and channel configuration. Disabling a feature preserves its data and previous permissions. Disabling event responses freezes current answers. Disabling the dashboard calendar hides the widget without changing feeds or events.

Run the server and Discord bot from the same version. Disabled Discord integrations stop processing new requests and updates. Previously posted messages remain on Discord. Disabling loot also suppresses loot notifications independently of other Discord features.

## Guild roles

On single-guild installations, the guild owner and platform administrators can open **Rollen** from the guild menu. They can assign one role per member with an active viewer key. The default **Mitglied** role retains ordinary member access. **Offizier** retains member access. **Raidleitung** can create, edit, hide and delete web events and see their participant details in the calendar. Guild settings, keys and role assignments require guild ownership or platform administration. Platform settings require a platform administrator.

Guild owners and platform administrators manage **Einladungen** (invitations) and **Kalenderfreigaben** (calendar sharing) separately in guild settings. New invitation links default to seven days and one redemption, with configurable expiry and redemption limits. Opening an invitation does not join a guild: recipients authenticate with Battle.net, subject to the existing registration policy, then confirm the join. Expired, exhausted or closed invitations cannot be redeemed again but do not invalidate existing memberships. Explicitly revoking access through an invitation retains the previous behavior: it revokes key-backed membership and delegated roles. Existing viewer keys remain valid until explicitly revoked.

Private guild ICS links can be individually named, expired, monitored for last successful access, rotated or revoked. Calendar shares are read-only bearer links, respect the existing guild calendar/visibility projection, and default to no expiry so calendar clients continue to synchronize. Rotating a link requires updating its URL in subscribing clients. New links are shown only once; the database stores a digest, not the plaintext token. Restrict access to reverse-proxy/access logs and avoid logging token-bearing invitation and calendar URL paths. Existing public and personal calendar URLs remain unchanged. Assignments and access management are recorded in the existing security audit log.

## Database and reverse proxy

Use a fresh PostgreSQL installation. Compose starts the database, web server and dedicated worker. It generates separate database credentials and initializes the schema automatically. There is no import step. Keep any unrelated volumes separate.

If using a trusted reverse proxy set GUILDWATCH_TRUST_PROXY=1 in .env and recreate the container. Ensure only the trusted proxy can reach port 8080 and that it overwrites forwarded headers. HTTPS is required for session cookies. Redact private ICS paths from proxy access logs. Do not expose the database.

## Calendar
Enable subscriptions in guild settings. Copy the .ics URL to Google Calendar (Other calendars > From URL), Outlook or Apple Calendar. Personal feeds filter by selected character, not verified character ownership. They require login and visible names/statuses, and honor membership revocation. Feeds use the guild time zone, default Europe/Berlin; no end time is fabricated. External calendar providers control refresh timing and can retain previously downloaded data.

## Privacy and account data

Account settings provide a JSON export and an explicitly confirmed deletion requiring renewed Battle.net authorization. Administrator and guild-owner accounts require an operator-managed transfer first. See [docs/PRIVACY.md](docs/PRIVACY.md) for retained shared data, external copies and operational responsibilities.

## Security
Owners manage approved guilds. Access keys are scoped, hashed and separately revocable. CSRF and secure cookies protect authenticated web actions.

## Recipes, characters and Raid & Loot

Profiles, guild membership and profession recipes come from the configured Blizzard Armory. The Battle.net account links matching characters automatically. Members pick their main from confirmed guild characters under **Meine Charaktere**.

Raid & Loot lists existing historical loot and newly observed Armory equipment at Epic quality or higher. Each character's first equipment state is a baseline. Moving or re-equipping an item already observed in the comparison history does not create another entry. Timestamps refer to the Armory observation, not the item's acquisition. The history is bounded to 90 days and 20,000 distinct equipment states. New findings respect both module and Gear visibility.

The configurable **New items** and **New recipes** dashboard widgets use a fresh cached Blizzard guild roster. **New items** requires previously observed equipment in the same slot and exact observation timestamps; an unreported slot or legacy day-only history cannot establish a dashboard change. **New recipes** shows up to five newly observed learned recipes from the [Forever source allowlist](recipe_endgame_catalog.json). The teaching item, crafted product, spell and public catalog recipe ID are stored separately. Initial observations establish a baseline; missing or inconsistent data cannot establish a learning event. The versioned allowlist includes 164 source-verified records: 72 crafted Tier 1 recipes, 36 Honored Merchant’s Favor endgame recipes (skill 275–300), 24 raid drops, ten Hyjal quest rewards, 17 dungeon drops and five world drops, including all 13 Tier 3 camp workstations. Direct enchants have no produced item. IDs are matched to the live public Forever catalog (Data by [Umbral Market](https://umbralmarket.com/forever)); an authenticated Blizzard profession profile is still required for final live acceptance. Unverified sources and trainer recipes are not included. The widgets make no synchronous Blizzard requests. Recipe learning history requires an explicit matching character identity in the upstream response; ambiguous numeric IDs are rejected. A read-only audit is available with `python scripts/audit_recipe_ids.py --public` and, on a dedicated isolated test checkout with dependencies installed, `python scripts/audit_recipe_ids.py --authenticated`. Use a separate Blizzard test application; enter secrets only at the local hidden prompts. Output contains numeric evidence only; unobserved recipe IDs are not accepted as verified. Neither command changes database state or authorizes activation.

Run `python tests/postgres_application.py` with a dedicated test database as described in [PostgreSQL setup](docs/POSTGRESQL.md).

## Optional Discord integration

One application/bot for the platform. Create it at https://discord.com/developers/applications and install it on the guild Discord server with bot and applications.commands scopes. Give the bot View Channel, Send Messages, Embed Links and Read Message History permissions in the desired text channels. Administrator permission is not required. Enable Developer Mode in Discord to copy server and channel IDs. For free-text questions also enable Message Content Intent in the Developer Portal (subject to Discord approval requirements for larger apps). The /rezept slash command works without Message Content Intent.

In the server's .env (do not commit or expose it):

```dotenv
DISCORD_BOT_TOKEN=your-discord-bot-token
DISCORD_MESSAGE_CONTENT=1
GUILDWATCH_PUBLIC_URL=https://YOUR-GUILDWATCH-HOST
```

```bash
git pull
docker compose --profile discord up -d --build
docker compose logs -f discord-bot
```

The optional profile runs exactly one bot process, using the same PostgreSQL database. Do not start multiple replicas. Without the profile, the website continues operating without a Discord token. In guild settings, a platform administrator assigns the Discord server ID. The guild owner then enters news, raid and recipe text-channel IDs and explicitly activates the integration and desired news types. The bot checks that each channel is on the assigned Discord server. Discord membership and channel permissions are separate from Guildwatch web visibility. Only select trusted channels: enabled news shares loot and character names, enabled roster display shares event participants, and recipe queries return crafter names. No web login credentials or upload keys are sent to Discord.

News establishes a baseline on the first scan, without replaying existing events or loot. Subsequent new records are posted once under normal operation. Discord delivery and database acknowledgement are not atomic; a process crash immediately after posting may repeat a news post. Raid messages are interactive embeds for native events; up to 25 upcoming visible events are maintained, with edits in place when data changes. Removed, hidden or disabled event posts are deleted if the bot still has access. Historical news is not recalled. Linked users can respond from Discord using the same signup service as the website. Large rosters are truncated in the embeds. The bot checks Guildwatch calendar state every 30 seconds.

Use /rezept suche:Arkanitbarren, or in the configured channel ask "Wer kann Arkanitbarren?" / "Wer stellt Runenstofftasche her?". A local regex and fuzzy name matcher searches cached recipe/item names and IDs, with a per-user cooldown. No LLM service, no chat archive, no raw message forwarding. Results only come from the mapped WoW guild. On native installations recipe search uses names from the cached Blizzard profession profiles.


## Automatic server updates (Linux/systemd Docker host)

Install the updater once in a **root-owned production checkout** of the public GitHub repository, on branch main. Requires systemd, git, Docker Compose, Python 3 and flock (util-linux). The web service and, if desired, the Discord service must already be deployed. Do not mount the Docker socket inside the web application.

```bash
cd Guildwatch
git pull --ff-only
docker compose --profile discord up -d --build
sudo bash scripts/install-auto-update.sh
```

Omit `--profile discord` if you do not use the bot. The timer checks GitHub every two minutes and requires successful push CI AND independent RSA approval of the exact fast-forward main commit. Complete the one-time service transition and validate signed updates (#47) before enabling this updater. It preserves .env, Docker volumes and the running/disabled state of the optional Discord service. No integrated backup or restore is performed. Existing installations with legacy timers or a status override must follow the [retirement procedure](docs/OPERATIONS.md#transition-from-the-retired-backup-integration) before deployment. The updater builds images before recreating the services, then verifies /health and running container state. On failure it restores the prior checkout and image tags and blocks that failed commit until a new commit arrives. It does not roll back database writes or automatically reverse schema changes. The bot's live Discord authentication is not verified by the health check. Do not perform concurrent manual Git operations/deployments while the timer is active.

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

The updater uses outbound GitHub access, no webhook, no GitHub credentials and no privileged updater inside Docker. Only trusted maintainers should have write access to main: a successful CI build is not a security review. A host interruption during deployment or a failed rollback can require manual recovery. The mock-host tests exercise CI gating, archive preservation and rollback decisions, not a real Docker production deployment.

## Rebranding and domain migration
Follow the [service setup](docs/SERVICE_MIGRATION.md), [environment settings](docs/ENV_MIGRATION.md), [repository guide](docs/REPOSITORY_MIGRATION.md) and [hostname guide](docs/DOMAIN_MIGRATION.md). Keep the Compose project name stable across future updates.

Discord loot embeds now link to the German Forever Wowhead item page and show the recipient, item quality, cached tooltip stats and a rendered PNG tooltip when Attach Files is permitted. The bot automatically provisions nine reusable application emojis from the same class icon source as the portal. Missing icons or class metadata fall back to text; no server emoji management permission is required. Existing loot posts are not replayed.


The health endpoint verifies that the PostgreSQL database and required tables are readable before reporting success. Discord raid posts are reconciled on startup and at least every ten minutes while configured: if a tracked message was deleted, the bot recreates it even when the event itself did not change. Loot attachments are closed even when sending fails or permissions change.


## Security

Browser authentication uses Battle.net. Security logs remain available.

Guild calendar data has a 16 MiB storage limit per guild. Writes that exceed it roll back. Discord allows up to 16 queued searches globally and 12 searches per minute per guild.

The web, worker and bot containers use read-only root filesystems, drop Linux capabilities, prohibit privilege escalation, limit CPU/memory/PIDs and use an isolated temporary filesystem. For compatibility the existing published port is preserved. Set `GUILDWATCH_BIND_ADDRESS=127.0.0.1` for a host-local reverse proxy, or use a restricted private interface/network for a remote reverse proxy; block external access to port 8080. Set `GUILDWATCH_TRUSTED_HOSTS=YOUR-GUILDWATCH-HOST,127.0.0.1,localhost` to match actual hostnames including internal health probes. Enable proxy trust only behind a trusted proxy that overwrites forwarding headers. Keep database and any existing archives private. Calendar URL tokens should be redacted in upstream proxy access logs.

### Signed automatic updates (mandatory after security upgrade)

The first hardened server version must be installed from a separately trusted checkout or artifact. Stop the old updater before this one-time transition. The new server updater requires BOTH successful push CI and a detached RSA/SHA-256 approval signature for the exact commit. No private signing key is stored in GitHub or shipped to clients.

On a separate trusted signing workstation (not the Docker host or repository), create the signing key:

```bash
umask 077
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:3072 -aes-256-cbc -out guildwatch-signing-private.pem
openssl pkey -in guildwatch-signing-private.pem -pubout -out guildwatch-update-public.pem
```

Transfer only the public key independently to the root-owned server state directory as `/var/lib/guildsync-auto-update/update-public.pem` (root:root, 0644; parent 0700). Verify its fingerprint out of band. Keep the encrypted private key offline. After reviewing the exact artifact/commit and confirming CI, use the trusted copy of `scripts/sign-release.sh PRIVATE_PEM Server COMMIT_SHA` on the signing workstation with authenticated gh CLI. Do not sign an unreviewed download. The script uploads only the detached signature, never the private key. The deployed updater automatically checks and installs approved versions; unsigned releases are not installed. Signing is a manual independent approval, not a fully automated signing service. Key rotation requires independent redistribution of the new public key. If the key or GitHub account is compromised, disable auto-updates immediately and rotate trust manually.

The server checks current main, so approve the latest successful main commit, not a stale commit. The original server updater cannot verify signatures; disable it before bootstrapping the security version.

GitHub's dependency-review API is not enabled/available for this repository (HTTP 403 on the first run). The strict pip-audit check of the resolved production dependency graph remains a mandatory CI gate instead. The security update upgrades Flask and Pillow following the initial vulnerability scan.

Only the web service publishes a port. PostgreSQL uses an internal Docker network. Application logs rotate. CI checks the web service health, non-root UID and read-only root filesystem. Each application process uses its own PostgreSQL connection pool.


## Character profiles and personal calendars

Profiles are reachable from the roster and honor the selected Armory section visibility. Battle.net verification controls account-to-character links. The main choice controls how confirmed characters are grouped.

My Characters lists verified links, an upcoming event list with the same filters and provides revocable account-wide ICS subscriptions (all invitations or only available/accepted, confirmed or signed-up status 1/3/6). The calendar includes only upcoming non-hidden events for assigned characters, deduplicated by guild/event ID, and respects calendar, name and status visibility. It does not expose other participants. Google Calendar can subscribe using the private URL. Older character-filter URLs remain valid under their previous visibility rules for compatibility; the new UI no longer offers them.

Optional Armory: create a Blizzard developer API client and set `BLIZZARD_CLIENT_ID` and `BLIZZARD_CLIENT_SECRET` in the server's .env. The server uses client-credentials OAuth and the fixed EU/US profile-forever equipment endpoint, no redirects and bounded responses. A cache reserves refreshes across workers; successful data is cached six hours, missing data is retried after fifteen minutes. The API format is not officially stable for Forever; live credentials and a real character are required to validate it. Missing or unsupported gear is shown as unavailable, never invented. No credentials enter the browser or Discord bot.

Armory troubleshooting: `docker compose logs -f guildwatch` shows OAuth/equipment HTTP status and validation failures without logging tokens, URLs, credential values or response bodies. Forever's separate name/surname fields are supported. Missing credentials and unsupported realm identities are reported. Gunicorn's optional control socket is disabled to keep the root filesystem read-only. Failed Armory requests retain the existing retry interval (15 minutes).


## Armory 2.0

Character profiles now have separate lazily loaded sections with six-hour caches (stale data may be shown for up to seven days). In guild settings, the guild leader can enable individual sections (including gear) for visitors with roster access. Profession visibility also applies; own approved characters can see their own Blizzard sections when they have roster access. Gear history is access-controlled and supports timestamped comparisons; legacy daily samples and gaps are identified. See the character history controls and configured retention; historical observations do not prove item acquisition. Background updates cover professions; the other character sections refresh on profile visits. Missing values are not fabricated. Talent groups use numeric specialization IDs and Blizzard's static talent-tree index and node positions; when static layouts are unavailable learned talents remain visible. Blizzard recipe lists are also searchable from cached character profession data on the guild recipe page when both profession-section and recipe visibility permit it, without treating recipe IDs as spell IDs. Character-value snapshots are recorded on authorized statistics visits.

Battle.net login and character verification use the same callback; see setup above.

In guild settings enable Blizzard member sync and enter the guild slug from the official Armory. The roster refreshes on authorized profile/roster visits at most every six hours, validates guild name, ruleset and faction, and displays the verified roster as its member list. A mismatched or unavailable response is ignored. Render URLs are restricted to Blizzard's exact Forever render host/path; other upstream links are never followed.

Completed quests use the separately verified `/quests/completed` endpoint and share quest visibility. The active quest endpoint does not imply a zero completed count when it only contains a link.


### Character view refresh

Character names in the guild UI link to the canonical character page when the current viewer may see that roster and the character exists there. Names without a visible profile remain plain text; the change never grants roster access. Mobile taps follow character links; desktop hover retains the character tooltip.

Gear and talent icons use signed, bounded local endpoints for Blizzard's public media API, with item-catalog/fallback icons where available. Character media tries the full-size image, smaller/inset image and portrait in order; an unavailable upstream render is not fabricated. New image URLs are validated against the Blizzard render host. Talent panels use classic tree background art where a known specialization mapping exists. PvP rank badges are local styled indicators, not official rank artwork.

The statistics tab selects class-relevant values, with explicit healing/melee/tank spec hints for hybrids. The profession tab groups Blizzard recipes and skill data by profession and supports searching. Reputation factions are grouped by known Classic faction IDs, with a fallback group. The quest tab loads active and completed quests together, caches static zone metadata from https://gblaku.github.io/wow-forever-kb/api/quests.json (Forever knowledge base, public game data only), and uses Blizzard quest details on hover plus Wowhead links. Unknown zone/quest fields remain unknown. No character data is sent to the quest catalog provider. Achievements, mounts, pets and toys are removed from the character UI and retired cached sections are cleared. New live data formats still require verification on the deployed server.

## Native guild import (Armory)
For a self-hosted site, open Guild settings → Blizzard-Arsenal. The slug is suggested from the configured guild name (lowercase, spaces as hyphens, apostrophes removed); edit it if the official Armory uses another slug. Enable sync and click Import. The importer validates name, ruleset, faction and matching guild IDs before replacing the roster. EU/US are supported. Member names, IDs, class, level and numeric game rank come from Blizzard. Configured rank permissions and verified membership are refreshed; manual roles remain separate. The roster timestamp refers to the Blizzard fetch. Subsequent authorized page visits refresh at most every six hours, with a 15-minute failure cooldown; manual refresh has a one-minute cooldown and shares the existing API budget. Failed refreshes preserve the last successful roster for the same configuration for up to seven days. Changing or disabling the slug invalidates its cache, automatic character claims and automatic membership. The Docker web service runs the refresh automatically for the configured single-guild site. It checks the guild roster on the existing six-hour schedule, then fetches up to six profession profiles and two equipment profiles per minute, subject to API capacity. Profile refreshes are spread over a 24-hour cycle and use the shared API budget, leaving capacity for interactive Armory requests. The roster import setting also controls the background fetch. The recipe directory shows how many roster characters have cached profession data. The optional Discord bot reads the same cache for recipe queries on native sites. Forever-specific endpoints are community-documented; see https://mhuijskens.com/WoWForever/Api/ .

## Discord account linking

Battle.net remains the sole web login. Users link their Discord account using OAuth2 in the account page. The bot command `/guildwatch-verknuepfen` opens that page; `/guildwatch-trennen` removes the link. Links do not grant guild permissions. Existing verified links remain valid.

### Discord OAuth2

In the Discord Developer Portal create an application and bot, and register the exact redirect URI `https://YOUR-GUILDWATCH-HOST/auth/discord/callback`. Save Application ID, client secret and bot token in Settings → Discord-API (`/settings/admin/discord`). Add the bot using the generated link; select the server and channels in guild settings and enable the integration. Start (or restart after token changes) the optional bot service with `docker compose --profile discord up -d --build --force-recreate discord-bot`. Existing account links are retained; users can unlink and reconnect through OAuth2. Battle.net remains the only login provider. OAuth access tokens are not persisted; membership is verified when linking if enabled. Discord raid replies are supported; optional role and nickname synchronization is implemented, with opt-in and permission safeguards; live acceptance remains outstanding.

### Interactive raid signup

Create and edit events exclusively in the Guildwatch web calendar. The bot mirrors up to 25 upcoming events into the configured raid channel. Website and Discord use the same transactional response service. Signups use buttons only. The Specc button opens a private character/spec selector with WoW emojis. Role buttons filter the available specs. The bot no longer needs Add Reactions. Manage Messages is retained to remove old reactions and keep tracked raid posts clean; without it, the bot removes its own seeded reactions where possible. Capacity overflow is benched; the event-specific signup deadline applies to both clients. Use the withdraw button to cancel participation. Only linked accounts with current guild access may respond. Rebuild both services. The web editor supports finite series (up to 26 separately editable events), optional total and per-role caps, signup deadlines, and an event-specific reminder in the raid channel. Raid leaders can adjust roles and statuses of existing replies. Personal opt-in DM reminders, rolling recurring schedules (default generation lead time seven days), and separate visual lineup planning are implemented; live acceptance remains outstanding.

Class and spec emojis remain visible in participant lists and the private signup selector. Existing signup data is unaffected by removing reactions. Manually added reactions do not change attendance.

### Compact raid board and specialization choices

Native events include an editable raid-lead display name, separate Discord date/time/relative timestamps, four raid-role groups (Tank/Melee/Ranged/Healer), and status groups. Existing DPS responses are retained as unassigned; old shared DPS caps continue to apply across all damage roles. Optional talent-tree choices are player-declared and validated against the owned character class and selected role. The catalog is Classic-oriented, not a live check of Forever talents. Discord buttons open a private character/spec selector, and application emojis use existing WoW icon assets with class/text fallback. Participant names and specialization data respect the existing visibility settings. Long rosters are truncated with a web link. A rendered image card is not enabled. The raid lead label is informational, not a grant of permissions.

The raid board uses the configured role emoji source IDs: healer `898011741735235645`, tank `878310168289505301`, ranged `592446395596931072`, melee `734439523328720913`. If the source emoji belongs to the Guildwatch application, its ID is reused. Otherwise the bot attempts to import its public CDN PNG once under a stable application emoji name, reusing it on later starts. If unavailable, the Unicode role icon remains active. Imported emojis can have new IDs. Role icons are used in headers and buttons; talent-tree icons are provisioned separately and fall back to class icons/text.

### Spec-derived raid roles

Web and Discord signup selectors no longer ask for a separate role. The shared service derives it from the selected, class-validated spec. For ambiguous trees (Feral, Protection Paladin, Survival Hunter, Enhancement Shaman, Demonology Warlock) explicit role-specific spec variants retain the existing Classic-oriented role possibilities. Old multi-role spec keys are resolved using their stored role; old signups without specs are not silently reclassified. Role buttons filter the private spec picker. Non-attendance can be recorded without a spec. Existing role-only requests for characters without class metadata retain backward compatibility, while new spec-less attendance for known classes is rejected.

The web calendar now shows full-width raid boards with visible role and attendance groups, existing class and spec assets, Discord role emoji source images, a local-time countdown and direct signup controls. The view uses already visibility-filtered participant data. New native events default the raid lead to the creator’s selected guild main or account name; explicit overrides are preserved on edit. Clearing the raid-lead field restores the stored original creator for new-format events. Older events without creator metadata cannot be reliably backfilled. The raid lead is a display label, not a permission grant.

### Local web assets

All website images (WoW icons, talent backgrounds, character renders, Discord avatars and raid-role icons) use same-origin endpoints. The server fetches only validated image paths from the fixed game/Discord CDN allowlist, without forwarding cookies, authorization headers or upstream redirects. Signed URLs prevent arbitrary proxy requests. Valid raster images are re-encoded and cached in `web-assets/` on the separate `assets` volume (periodic trimming, target 512 MiB / 12,000 files). Character images refresh daily; other assets after 30 days; stale copies remain available on temporary failure. Missing images use local placeholders or the character-render fallback, never an external browser redirect. Existing locally cached WoW icons are reused. CSP limits image/font/media/connect sources to the local site (inline data images are permitted). Explicit external navigation links, Battle.net/Discord OAuth and Discord posts are unchanged. The server still needs upstream connectivity for uncached assets and API data.

Dashboard layout preferences are stored per Battle.net-linked account in PostgreSQL (`dashboard_layout`, version 1), including stable widget IDs, order and hidden widgets. Existing calendar filters are retained; previously hidden calendars are migrated. Reset restores the default layout and calendar filter. Unknown widget IDs are ignored. The widget editor is provided by DASH-01/DASH-02.

Use Customize dashboard to select individual widgets. Unavailable widgets are omitted server-side based on current guild access and module switches. The editor preserves preferences for temporarily unavailable widgets; reset restores the default layout.

Reorder dashboard widgets by dragging or using the up/down buttons (keyboard and touch compatible), then save. Hidden widgets keep their order; unavailable widgets retain their slots.

The verified-character widget shows only the current account's eligible guild characters from the fresh official roster and Battle.net verification; main first, with class icons and accessible profile links when roster visibility permits. The event widget uses the calendar's own visibility rules, personal responses and guild timezone, with direct links to the event response form.

Optional dashboard widgets show personal epic gear changes, professions, responses to currently visible raids, and visible upcoming guild events. These are local-cache observations, not Warcraft Logs attendance or guaranteed item drops. Missing cache data is distinguished from recorded zero counts, and module/roster visibility checks apply. No per-character remote API calls are made for these widgets.

UI language and WoW data language are independent and can be changed through the profile popup or Account settings. Armory sections and equipment use the requested API locale and locale-specific cache/attempt keys; regional-default entries retain their original keys. The guild recipe index retains canonical recipe observations, resolves known localized names, and the profession profile marks regional-language fallback when localized data is unavailable. Canonical equipment history is not overwritten by an alternate locale. Discord public raid embeds use the Control Center Discord language (German default); interaction feedback uses the Discord user's locale. Missing translations fall back to source text. The catalog regression test checks literal UI filter keys.

The Control Center's Public landing page section enables optional public presentation. About/recruitment text can be written separately in German and English (German fallback). Each block requires explicit opt-in; events show only titles and start times and require a public guild plus non-hidden events. The optional overview link also requires a public guild. No roster or participant data is included in the landing payload. The existing public welcome, logo and sign-in remain available; signed-in users still go straight to their dashboard.

The Control Center offers Classic, Emerald, Amethyst, Steel blue, Ember, Light parchment and Classic parchment palettes. Optional custom accent colors must be six-digit hexadecimal colors and meet 4.5:1 contrast against all main palette surfaces. Preview is client-side, with server-side validation on save; uncheck the custom accent to restore the palette default. WoW class/item colors and signup statuses remain separate. Existing logo/favicon are unchanged. Production responsive and real-touch acceptance (QA-13) remains a prerequisite for release.

## Warcraft Logs (optional, Forever)

Create a client in Warcraft Logs Forever, then open Settings → Warcraft Logs (`/settings/admin/warcraft-logs`). Enter the client ID and secret and the 16-character code of a **public Forever Onyxia report**. Enable and save to test OAuth and the GraphQL report; the module is disabled on fresh installations. Uncheck and save to disable without network access. An empty secret retains the previous value only when the client ID is unchanged. Credentials are stored in the protected PostgreSQL database (protect the host and backups), and access tokens are kept only in server process memory. The UI never returns the secret or token. The check rejects non-public reports and requires Forever Onyxia zone 3001; it stores only a verification timestamp, not report data or code. Failed tests preserve the previous configuration. API calls use fixed HTTPS endpoints, an eight-second socket timeout, no redirects, bounded responses, quota checks and an administrator rate limit. Public client credentials cannot read private reports. No report import is implemented in this change.

Official documentation: https://www.archon.gg/wow-forever/articles/help/api-documentation ; public example zone: https://forever.warcraftlogs.com/zone/rankings/3001/ ; public reports listed at https://forever.warcraftlogs.com/guild/reports-list/835250 . The API contract is fixture-tested; authenticated live access requires a real client and public report code and is not verified by CI.


### Isolated browser QA access (development only)

Battle.net remains the normal login provider. For isolated, disposable test data only, opt in explicitly in that test deployment's `.env`: `GUILDWATCH_QA_LOGIN_ENABLED=1`, `GUILDWATCH_DEPLOYMENT_ENV=test`, and `GUILDWATCH_QA_LOGIN_ORIGIN=https://test.example.org` (the exact HTTPS test origin; if `GUILDWATCH_PUBLIC_ORIGIN` is set it must match). Recreate the web container. Never enable on a production database or domain; keep the trusted reverse proxy and backend isolation intact. There is no passwordless public admin endpoint: the test browser opens `/qa/login`, displays a pairing code, and waits for the host operator to run `docker compose exec guildwatch python app.py qa-approve CODE` (or explicitly select an existing linked test account with `--user-id ID`). The default requires exactly one Battle.net-linked administrator. Approve only a code from the intended test browser. Then click **Complete approved login** in that same browser. Pairing expires after ten minutes, is single-use, and the server-side session and QA-specific signed browser cookie expire after seven days from successful pairing (not a rolling extension). Normal Battle.net sessions retain their 12-hour lifetime; existing QA sessions retain their original expiry and must be paired again. Existing roles apply; no account or role is created. This does not test Battle.net OAuth itself or authenticate to Discord. Audit actions distinguish QA login; do not use QA sessions to test real identity-provider proof. Revoke all QA sessions and pending approval with `docker compose exec guildwatch python app.py qa-revoke`; set the flag back to `0` and recreate the web container. With the mode off or wrong origin, QA sessions and the route are rejected; revoke before subsequent re-enablement. Never approve QA against production data. Existing module activation gates remain unchanged.


### Optional isolated QA Docker diagnostic feed (#312)

Only on a disposable, isolated test host with the existing paired QA login enabled.
In addition to the QA settings above, set `GUILDWATCH_QA_LOGS_ENABLED=1` in the
test deployment's `.env`. From the same checkout and Compose project:

```sh
mkdir -p .qa-logs
chmod 0755 .qa-logs
docker compose -f compose.yaml -f compose.qa-logs.yaml up -d --no-deps --build guildwatch
python3 qa_log_feed.py --confirm-isolated-test --watch
```

Run the collector on the host as an operator who already has Docker access, not
inside a container. Keep it running in a dedicated terminal or authorized host
service. One-shot collection is available by omitting `--watch`. The collector
uses the current Compose project settings; retain the same project name.
Open `/qa/logs` or the link in the QA banner using the approved administrator's
QA browser. Normal Battle.net sessions, non-admin QA sessions, expired/revoked
sessions and other origins cannot view the feed. A snapshot expires after 90
seconds; no raw messages or credentials are displayed. Events are fixed
categories only, with timestamps and bounded sample counts (up to 200 lines,
100 events per service in the last 15 minutes). No remote commands, Docker
socket, container filesystem, host shell, environment dump or log download.
An absent profile/service can produce zero sampled lines; collection is not
proof that the service is running. Existing module activation gates are untouched.

Stop the collector (Ctrl-C), set `GUILDWATCH_QA_LOGS_ENABLED=0`, recreate the
web container and remove the optional overlay for normal deployment. Revoke
QA sessions as described above when QA ends. Do not copy the feed directory
into source control or serve it as static files.
