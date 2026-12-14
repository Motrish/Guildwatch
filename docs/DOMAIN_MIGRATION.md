# Public hostname migration (#78)

The Discord bot uses the configured Blizzard public origin first, then GUILDWATCH_PUBLIC_URL or GUILDSYNC_PUBLIC_URL. No deployment-specific fallback is provided. Configure a valid HTTPS origin before starting the bot. Web OAuth and ICS paths/identifiers remain unchanged.

To change hostname, keep the old DNS/TLS and endpoint reachable until subscribers migrate. Register the new exact Battle.net and Discord callback URLs before switching the application. Review reverse proxy headers, trusted hosts and public origin together; do not silently rewrite saved settings, tokens or ICS URLs. Restart the bot after updating the origin; previously posted messages may retain old links. Existing external calendar subscriptions must be reconfigured or served at the old hostname. Test the new origin on a separate instance before cutting over. Roll back configuration and proxy together if OAuth fails. No live DNS or callback changes performed.
