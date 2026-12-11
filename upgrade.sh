#!/usr/bin/env bash
# AllSkyKamera Update Engine v0.5.6

set -euo pipefail

ROOT="$(cd -- "$(dirname -- "$0")" && pwd)"

RUNTIME="$HOME/.local/lib/allskykamera-updater/runtime/update_runtime.py"

case "${1:-}" in
    --apply|--rollback|--recover|--history)

        if [ ! -f "$RUNTIME" ]; then

            echo "Independent update runtime missing." >&2

            exit 2
        fi

        exec /usr/bin/python3 -I -B \
            "$RUNTIME" "$@"
        ;;
esac

cd "$ROOT"

exec /usr/bin/python3 -m updater.engine "$@"
