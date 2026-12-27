# Installation on a new host

This guide starts a new single-guild deployment with an empty [PostgreSQL database](POSTGRESQL.md). Preserve unrelated volumes. For future updates see [operations](OPERATIONS.md).

## Host preparation

Install Git, Docker Engine and Compose v2 on a supported Linux host. Configure DNS, TLS and a trusted HTTPS reverse proxy. Restrict SSH and Docker administration to operators. Never expose the Docker socket to Guildwatch.

    git clone https://github.com/Motrish/Guildwatch.git
    cd Guildwatch

Use a private .env file (chmod 600). Example for a proxy running on the same host:

    GUILDWATCH_BIND_ADDRESS=127.0.0.1
    GUILDWATCH_BIND_PORT=8080
    GUILDWATCH_PUBLIC_ORIGIN=https://YOUR-GUILDWATCH-HOST
    GUILDWATCH_TRUSTED_HOSTS=YOUR-GUILDWATCH-HOST,127.0.0.1,localhost
    GUILDWATCH_TRUST_PROXY=1

Replace the hostname everywhere. The legacy proxy variable remains supported; do not rename the Compose project or named volume. For a remote reverse proxy, bind a restricted private interface instead and firewall the port. The proxy must overwrite forwarded proto and client address, preserve the public Host and forward to the configured host bind port (8080 in this example; container port remains 8080). Enable proxy trust only with direct backend access restricted.

    docker compose config --quiet
    docker compose up -d --build
    curl -fsS https://YOUR-GUILDWATCH-HOST/health
    docker compose exec guildwatch python app.py setup-token

Keep the printed setup code private. Create a Blizzard application and register the exact redirect URI described in CONFIGURATION.md.

## Browser setup

Open /setup over the public HTTPS address. Enter exact guild name, region, ruleset, faction, guild slug and Blizzard client credentials. EU/US support automatic membership. Select the desired registration policy; guild-only registration requires a supported region and slug. Complete Battle.net authentication to create the first administrator. If OAuth is cancelled, return to /setup and retry; the token is consumed only upon successful setup. Regenerate the code from the host if lost. Do not create a user by editing PostgreSQL.

Verify dashboard, private guild visibility, `/settings/admin/appearance` (the legacy `/admin` redirects there), and `/health` after restarting the service. Start the optional bot only after its configuration is complete.

## Acceptance

Record host/Compose versions, exact Git commit, HTTPS and health results, restart, setup-token replay refusal and private-data access tests in #33. Redact tokens and user identities. This guide has not been validated on an independent live host.

### Setup button does not respond

If the setup action is disabled, read the message directly above it. Generate the one-time setup code with `docker compose exec guildwatch python app.py setup-token` and reload the page; do not share that code. If Guildwatch does not detect HTTPS behind a trusted reverse proxy, ensure that the proxy overwrites `X-Forwarded-Proto` with `https` and configure `GUILDWATCH_TRUST_PROXY=1` in the deployment only when direct untrusted access to the backend is prevented. Recreate the web service using the operator-approved deployment procedure if configuration changes are required. Never disable TLS or CSRF checks. Correct highlighted required fields and use the exact public origin without a trailing slash. The Blizzard connection test precedes the OAuth page; if automatic navigation is unavailable, the continuation page has a normal link. A cancelled setup retains the code until successful callback.
