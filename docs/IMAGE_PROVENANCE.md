# Docker image revision evidence

The application Dockerfile records `org.opencontainers.image.source` and
`org.opencontainers.image.revision`. All three application services inherit
the same Compose build argument `GUILDWATCH_BUILD_REVISION`. The default is
the literal `unknown`; absent labels or `unknown` are **not verified**.
Explicit revisions must be full lowercase 40-hex commit SHAs.

This metadata is diagnostic, not release authorization, a signed attestation,
or proof of a byte-identical base image, packages, volumes or effective
runtime settings. It is not read by application or activation code. Existing
signed-update, CI, activation and production restrictions are unchanged.

## Build a separately tagged reference image (no deployment)

On an authorized **isolated build host**, from a reviewed Git checkout,
archive the exact committed tree, rather than passing a potentially dirty
working directory or secrets to Docker. This builds an image; it does not
create/restart containers, change Compose configuration or enable anything.
Do not run it on a production host as part of live QA.

```bash
(
  set -euo pipefail
  revision=$(git rev-parse --verify 'HEAD^{commit}')
  context=$(mktemp -d)
  trap 'rm -rf -- "$context"' EXIT
  git archive --format=tar "$revision" | tar -xf - -C "$context"
  docker build --build-arg "GUILDWATCH_BUILD_REVISION=$revision" \
    --tag "guildwatch:git-$revision" "$context"
  docker image inspect "guildwatch:git-$revision" \
    --format '{{.Id}} {{index .Config.Labels "org.opencontainers.image.revision"}}'
)
```

For an independently authorized Compose build, supply
`GUILDWATCH_BUILD_REVISION` only when the build context is known to match that
exact commit. The same argument applies to the web, worker and optional bot.
Ordinary existing deployment commands without this argument still work, but
produce `unknown` metadata. Do not retroactively label a running image or
reuse a stale value in .env to make a QA result green. CI passes the actual
tested checkout's SHA and asserts the exact image IDs used by web and worker.

## Read-only evidence from a running Compose project

Use the existing project directory, project name, Docker context and overrides
for the authorized staging deployment. This prints only selected public
metadata, not complete inspect JSON or environment variables.

```bash
(
  set -euo pipefail
  expected=$(git rev-parse --verify 'HEAD^{commit}')
  for service in guildwatch worker; do
    container=$(docker compose ps -q "$service")
    test -n "$container"
    image=$(docker container inspect "$container" --format '{{.Image}}')
    test -n "$image"
    revision=$(docker image inspect "$image" \
      --format '{{index .Config.Labels "org.opencontainers.image.revision"}}')
    source=$(docker image inspect "$image" \
      --format '{{index .Config.Labels "org.opencontainers.image.source"}}')
    printf '%s image=%s revision=%s source=%s\n' "$service" "$image" "$revision" "$source"
    test "$revision" = "$expected"
    test "$source" = 'https://github.com/Motrish/Guildwatch'
  done
)
```

If either image cannot be inspected, the labels are missing, or a revision
does not match, record missing/mismatched evidence. Do not rebuild, recreate,
retag or restart just to make a read-only acceptance pass. Compare both
running containers' relevant source/asset hashes with the reference commit
and record the actual image IDs, build process, checkout and runtime
isolation separately. #229 remains a live acceptance issue until those
independent operator checks are completed.
