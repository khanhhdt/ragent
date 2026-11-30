#!/bin/sh
set -eu
case "${1:-}" in
  rag) feature=rag; shift; set -- --profile rag "$@" ;;
  agent) feature=agent; shift; set -- --profile agent "$@" ;;
  combined) feature=combined; shift; set -- --profile rag --profile agent "$@" ;;
  *) echo "Usage: sh infra/pilot.sh {rag|agent|combined} [--profile observe] COMMAND" >&2; exit 2 ;;
esac
cd "$(dirname "$0")/.."
export FEATURE_PROFILE="$feature"
exec docker compose --env-file "${RAGENT_PILOT_ENV_FILE:-.env.pilot}" -f compose.pilot.yml "$@"
