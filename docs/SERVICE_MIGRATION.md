# Compose services

Start a fresh installation with [the installation guide](INSTALLATION.md). Use a distinct project and port when another deployment exists. Do not reuse its data volumes or let two installations post to the same Discord server.

The standard services are `postgres`, `guildwatch` and `worker`. Enable `discord-bot` with the discord profile. Verify `docker compose ps`, /health and job timestamps before enabling the [signed updater](OPERATIONS.md). Preserve this project name across subsequent updates.
