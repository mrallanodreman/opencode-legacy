#!/usr/bin/env bash
# Run on the owner's own Docker host as a non-root user. Deploy only released
# commits or an explicitly requested initial commit; validate before replacing.
set -euo pipefail
umask 077
state="${XDG_DATA_HOME:-$HOME/.local/share}/opencode-legacy-remote"
mkdir -p "$state/releases"
chmod 700 "$state"
exec 9>"$state/deploy.lock"
flock -n 9 || exit 0
test -f "$state/.env" || { echo "Missing private deployment configuration"; exit 1; }
repo=https://github.com/mrallanodreman/opencode-legacy.git
if [[ ! -d "$state/repo/.git" ]]; then git clone --no-checkout "$repo" "$state/repo"; fi
git -C "$state/repo" fetch --tags origin main
if [[ ${1:-} == --commit ]]; then
  [[ ${2:-} =~ ^[0-9a-f]{40}$ ]] || exit 2
  sha="$2"
else
  tag="$(git -C "$state/repo" tag --sort=-version:refname | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' | head -n1)"
  [[ -n "$tag" ]] || exit 0
  sha="$(git -C "$state/repo" rev-parse "$tag^{commit}")"
fi
git -C "$state/repo" merge-base --is-ancestor "$sha" origin/main
old="$(cat "$state/deployed" 2>/dev/null || true)"
[[ "$sha" != "$old" ]] || { echo "Already deployed $sha"; exit 0; }
if [[ -n "$old" ]] && ! git -C "$state/repo" merge-base --is-ancestor "$old" "$sha"; then
  echo "Refusing rollback or divergent release"; exit 1
fi
dir="$state/releases/$sha"
mkdir -p "$dir"
git -C "$state/repo" archive "$sha" | tar -x -C "$dir"
[[ -f "$dir/Dockerfile" && -f "$dir/compose.yaml" ]] || { echo "Release does not include remote container"; exit 0; }
(cd "$dir" && python3 -m unittest discover -s tests -q)
img="opencode-legacy-remote:$sha"
docker build -t "$img" "$dir"
docker run --rm --cap-drop ALL --security-opt no-new-privileges "$img" python3 /opt/opencode-legacy/bridge/opencode_legacy_bridge.py --probe
cat > "$state/compose.override.yaml" <<'YAML'
services:
  opencode-legacy:
    image: ${DEPLOY_IMAGE:?}
    ports:
      - "127.0.0.1:8097:8080"
YAML
compose() {
  local commit="$1"; shift
  DEPLOY_IMAGE="opencode-legacy-remote:$commit" docker compose -p opencode-legacy-remote --env-file "$state/.env" -f "$state/releases/$commit/compose.yaml" -f "$state/compose.override.yaml" "$@"
}
healthy() {
  local n
  for n in $(seq 1 20); do
    if curl --silent --fail --max-time 3 http://127.0.0.1:8097/healthz >/dev/null &&
       [[ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 -X POST -H 'Content-Type: application/json' -d '{}' http://127.0.0.1:8097/v1/open)" == 401 ]]; then
      return 0
    fi
    sleep 2
  done
  return 1
}
if compose "$sha" up -d --no-build && healthy; then
  printf '%s\n' "$sha" > "$state/deployed.tmp"
  mv "$state/deployed.tmp" "$state/deployed"
  echo "Deployed $sha; local gateway healthy and unauthenticated access rejected"
else
  echo "New deployment failed; restoring prior service"
  if [[ -n "$old" ]]; then compose "$old" up -d --no-build; else compose "$sha" stop; fi
  exit 1
fi
