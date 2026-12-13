# Compose service migration (#75)
 
The new service is guildwatch. The named calendar volume, Compose project, container UID, database path and bot profile remain unchanged. Do not change project name or working directory. Never use down -v. This rename requires a one-time operator-controlled transition; the old automatic updater cannot safely perform it.

1. Disable the existing guildsync-auto-update timer and stop any running update. Record the current commit, project name, existing calendar volume and whether the bot is running. Back up SQLite and configuration using the old service name.
2. On the old checkout stop the bot (if active) and guildsync. Keep the old containers stopped until the new service has been verified. Do not start two web services against the same volume.
3. Switch to the reviewed new commit in the same checkout/project. Inspect docker compose config and verify that the calendar volume resolves to the existing volume, not a new one. Start docker compose up -d --build guildwatch. Verify the existing guild/account/calendar and /health. Start the optional bot only if previously enabled.
4. Remove the stopped old service container only after verification, without removing any volume. Reinstall/re-enable the updater only after the repository compatibility and signed-update checks (#77, #47).
5. Rollback: stop the new bot and web service, restore the previous checkout and start guildsync in the same project. Do not automatically restore an older DB over new writes. If a schema is incompatible, follow approved recovery procedures.

No production migration is performed by this change. Fresh-host, existing-volume and rollback acceptance must be performed on an isolated Docker host (#33/#48). The updater deliberately refuses to proceed when the expected new service is not running. Legacy systemd unit names and state path remain stable.
