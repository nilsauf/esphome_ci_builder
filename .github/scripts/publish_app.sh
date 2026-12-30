#!/usr/bin/env bash
# Run only after both native builds pass and the package is publicly readable.
set -euo pipefail

tag="$IMAGE:$VERSION"
work=$(mktemp -d)
awk -v heading="## $VERSION" '
  /^## / { if (found) exit; found = ($0 == heading); next }
  found && NF { print }
' bridge/CHANGELOG.md > "$work/notes"
test -s "$work/notes"

echo "$GH_TOKEN" | docker login ghcr.io -u "$GITHUB_ACTOR" --password-stdin
# Retry a failed GitHub release without replacing an image users can already pull.
if ! docker buildx imagetools inspect --raw "$tag" >/dev/null 2> "$work/error"; then
  if ! grep -Eiq 'manifest unknown|: not found' "$work/error"; then
    cat "$work/error" >&2
    exit 1
  fi
  docker buildx imagetools create --tag "$tag" "$IMAGE:$GITHUB_SHA-amd64" "$IMAGE:$GITHUB_SHA-arm64"
fi
docker buildx imagetools inspect --format '{{json .Image}}' "$tag" > "$work/images"
jq -e --arg sha "$GITHUB_SHA" '
  length == 2 and
  ([.[] | select(.os=="linux" and .config.Labels["org.opencontainers.image.revision"]==$sha)
    | .architecture] | sort == ["amd64","arm64"])
' "$work/images" > /dev/null || {
  echo "::error::Unexpected revision or architectures for $tag. Use a new version."
  exit 1
}

if ! gh release view "v$VERSION" >/dev/null 2>&1; then
  flags=()
  if [[ "$STAGE" == experimental ]]; then flags+=(--prerelease); fi
  gh release create "v$VERSION" --target "$GITHUB_SHA" --notes-file "$work/notes" \
    --title "ESPHome CI Builder $VERSION" "${flags[@]}"
fi
