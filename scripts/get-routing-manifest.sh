#!/usr/bin/env bash
# Print the routing manifest: hash-gated disk cache when fresh, else regenerate.
#
# Cache inputs: the two generator scripts plus every INDEX file the manifest
# reads (skills and pipelines; overlay agents render only for a request, which
# bypasses the cache). Any byte change invalidates the hash and forces a regenerate.
# Missing optional files (INDEX.local.json, installed indexes) contribute
# nothing to the hash. Installed index dir (installer spec 7.2): $VEXJOY_INDEX_DIR,
# else <runtime>/vexjoy/index for a ~/.<runtime>/scripts dir, else
# ~/.claude/vexjoy/index. Keep in step with hooks/lib/manifest_cache.py.
#
# --request-file PATH: gate private (overlay) entries on the request text, as
# /d and pre-route.py do (routing_index_merge.gate_private_entries). When a
# private source exists (an installed index with an overlay origin, or a legacy
# INDEX.local.json), the generator runs with the request instead of the cache,
# since the cache holds every entry. With no private source, the cache serves.
set -u

REQUEST_FILE=""
if [ "${1:-}" = "--request-file" ] && [ -n "${2:-}" ]; then
  REQUEST_FILE="$2"
fi

SDIR="$(cd "$(dirname "$0")" && pwd)"
BASE="$(dirname "$SDIR")"
# Hashed repo files live under the resolved base; ~/.claude/scripts is a symlink into the repo.
RBASE="$(dirname "$(cd "$(dirname "$0")" && pwd -P)")"
CACHE="${HOME}/.claude/cache/routing-manifest.txt"
CHASH="${HOME}/.claude/cache/routing-manifest.hash"
case "$(basename "$BASE")" in
  .*)
    CACHE="$BASE/cache/routing-manifest.txt"
    CHASH="$BASE/cache/routing-manifest.hash"
    ;;
esac
if [ -n "${VEXJOY_INDEX_DIR:-}" ]; then
  IDX="$VEXJOY_INDEX_DIR"
else
  case "$(basename "$BASE")" in
    .*) IDX="$BASE/vexjoy/index" ;;
    *) IDX="${HOME}/.claude/vexjoy/index" ;;
  esac
fi

PYTHON_BIN="python3"
if [ -x "$BASE/vexjoy/bin/python3" ]; then
  PYTHON_BIN="$BASE/vexjoy/bin/python3"
elif [ -x "${HOME}/.claude/vexjoy/bin/python3" ]; then
  PYTHON_BIN="${HOME}/.claude/vexjoy/bin/python3"
fi

_sha256() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum | cut -d' ' -f1
  elif command -v shasum >/dev/null 2>&1; then
    shasum -a 256 | cut -d' ' -f1
  else
    return 1
  fi
}

# An agents index that lists any agent may hold a private overlay agent (the
# installed index stamps no origin on agents), so it also takes the generator
# path; with no request the manifest lists no agents, so agent indexes are not
# cache inputs.
if [ -n "$REQUEST_FILE" ] && {
  grep -qs '"overlay:' "$IDX/skills.json" || [ -e "$RBASE/skills/INDEX.local.json" ] ||
    grep -qs '"file"' "$IDX/agents.json" || [ -e "$RBASE/agents/INDEX.local.json" ]
}; then
  "$PYTHON_BIN" "$SDIR/routing-manifest.py" --request-file "$REQUEST_FILE"
elif [ -s "$CACHE" ] && [ -s "$CHASH" ] && [ "$(cat "$SDIR/routing-manifest.py" "$SDIR/routing_index_merge.py" "$RBASE/skills/INDEX.json" "$RBASE/skills/INDEX.local.json" "$RBASE/skills/workflow/references/pipeline-index.json" "$RBASE/skills/process/workflow/references/pipeline-index.json" "$IDX/skills.json" 2>/dev/null | _sha256)" = "$(cat "$CHASH")" ]; then
  cat "$CACHE"    # cache hit: manifest read from disk, no Python start
else
  "$PYTHON_BIN" "$SDIR/routing-manifest.py"
fi
