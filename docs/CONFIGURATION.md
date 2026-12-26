# Configuration and integration

## Battle.net

At https://develop.battle.net/ create an OAuth application. Register exactly:

    https://YOUR-GUILDWATCH-HOST/account/battlenet/callback

Use the public HTTPS origin without a trailing slash in the setup or Settings → Battle.net & Blizzard API (`/settings/admin/blizzard`). GUI settings override the environment. Client ID changes are blocked after identities are linked; use the existing client for secret rotation. Never put secrets in issue reports. Battle.net is the only web login; its MFA is managed by Blizzard.

Enable the guild roster in guild settings with the official Armory slug, exact identity and supported region. Review the system diagnostics (`/settings/admin/diagnostics`) for observations, cache coverage and API budget. A configured credential is not proof of successful live import.

## Discord (optional)

Create an application and bot at https://discord.com/developers/applications. Register:

    https://YOUR-GUILDWATCH-HOST/auth/discord/callback

Enter application ID, client secret and bot token in Settings → Discord-API (`/settings/admin/discord`). Select the intended server and trusted text channels in guild settings. Use bot and applications.commands scopes. Baseline channel permissions: View Channel, Send Messages, Embed Links and Read Message History. Attach Files is optional for loot images; Manage Messages is optional for removing old reactions. Do not grant Administrator. Opt-in rank and nickname synchronization requires the relevant Manage Roles or Manage Nicknames permission and sufficient hierarchy; only explicitly managed roles should be selected, never privileged roles. Enable Message Content Intent only if using free-text recipe queries.

The bot uses the configured Blizzard public origin first, then GUILDWATCH_PUBLIC_URL (legacy GUILDSYNC_PUBLIC_URL fallback). Configure a valid HTTPS origin before starting it. See [hostname migration](DOMAIN_MIGRATION.md) and [environment migration](ENV_MIGRATION.md). Start or recreate the bot after token changes:

    docker compose --profile discord up -d --build --force-recreate discord-bot

Run one bot replica. Link a Discord account via account settings. Linking does not grant guild rights. Test with disposable accounts and a test server before enabling role/nickname changes or DM reminders. Existing posts may remain after disabling modules.

## Warcraft Logs (optional)

Configure a Forever API client and a public Onyxia report code in Settings → Warcraft Logs (`/settings/admin/warcraft-logs`). Saving with the module enabled performs the connection test before committing settings; a failed test preserves the previous configuration. No automatic report import is currently provided. See #54 for required live verification.

## Roles and modules

Platform administrators manage global configuration. Guild owners manage guild settings and delegated roles. Raid leaders manage permitted native events and lineups. The raidlead display label grants no rights. Member access depends on verified membership or existing scoped legacy permissions. Module shutdown preserves data; validate direct URL access and background jobs before release. See #37 and #106.

Use account settings for personal calendar subscriptions and privacy controls. Treat subscription URLs as credentials; do not share or log them. External calendars and Discord may retain copies.
