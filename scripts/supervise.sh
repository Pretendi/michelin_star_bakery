#!/usr/bin/env bash
# Run the worker and restart it whenever it dies, as a platform like Nasiko would.
cd "$(dirname "$0")/.."
while true; do
  uv run worker
  echo "worker exited ($?); restarting in 2s…" >&2
  sleep 2
done
