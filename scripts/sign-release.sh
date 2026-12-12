#!/usr/bin/env bash
# Run only on a trusted signing workstation, after independently reviewing the exact release.
set -euo pipefail
umask 077
[[ $# == 3 ]] || { echo "Usage: $0 PRIVATE_PEM Server COMMIT"; exit 2; }
key=$(realpath "$1"); component=$2; tag=$3
repo="Motrish/Guildwatch_$component"
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
case "$component" in
 Server)
  [[ "$tag" =~ ^[0-9a-f]{40}$ ]] || exit 2
  sha=$tag
  tag="approved-$sha"
  printf 'Guildwatch_Server\n%s\n' "$sha" > "$tmp/server.manifest"
  openssl dgst -sha256 -sign "$key" -out "$tmp/server.sig" "$tmp/server.manifest"
  gh release create "$tag" "$tmp/server.sig" --repo "$repo" --target "$sha" --title "Approved server commit $sha" --notes "Detached signature for reviewed commit" --latest=false
  ;;
 *) exit 2;;
esac
