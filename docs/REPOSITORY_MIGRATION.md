# Repository migration (#77)

Canonical repository: https://github.com/Motrish/Guildwatch. Existing checkout paths and Compose project names remain unchanged. The updater accepts only the canonical origin and two historical repository aliases; API and signature download requests target the canonical repository. A historical origin must still resolve to the same repository and commit history; otherwise change the origin manually.

Stop the updater before migration. Back up the DB and configuration, inspect git remote -v, verify the current reviewed commit and use git remote set-url origin https://github.com/Motrish/Guildwatch.git if needed. Do not reclone over an existing production checkout. Follow SERVICE_MIGRATION.md when changing service name.

The signed manifest bytes remain Guildwatch_Server followed by newline, exact lowercase SHA, newline. This is a protocol domain separator, not a repository URL; changing it would break independently signed approvals. The signer uploads only the detached signature to the canonical repository. Existing independently provisioned public key remains unchanged. Never transfer the private key to the host. An old updater may require manual reviewed bootstrap; no approval should be signed across the service rename until the host transition is complete. Live QA #47 remains required.
