#!/bin/sh
set -eu
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:$PATH"
export PYTHONUNBUFFERED=1
# Desktop login can happen before Wi-Fi connects.
attempt=1
until GIT_TERMINAL_PROMPT=0 git pull --ff-only; do
    if [ "$attempt" -ge 3 ]; then
        echo "Update failed. Fun-Robotics was not started." >&2
        exit 1
    fi
    attempt=$((attempt + 1))
    sleep 5
done

exec uv run --no-project python diddyborg_web.py "$@"
