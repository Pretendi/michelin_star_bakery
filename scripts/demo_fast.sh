#!/usr/bin/env bash
# The whole scenario in about a minute, hands-free, without the kill (a restart alone takes ~30 s).
# Needs the worker started in fast mode:
#   STEP_SECONDS=0.3 COOL_SECONDS=2 CHILL_SECONDS=3 FAULT_RETRY_SECONDS=2 scripts/supervise.sh
set -euo pipefail
cd "$(dirname "$0")/.."
k() { uv run kitchen "$@" 2>/dev/null | tail -1; }
echo "▶ Order: 10 agents fan out; most stop on purpose."; k order "Wedding croquembouche for 80"
sleep 14
echo "▶ Eggs arrive (depletion)."; k eggs
sleep 3
echo "▶ The couple answers (ambiguity) · the chef approves the gold leaf (authority: pause and resume)."
k couple "It's a severe nut allergy, nothing with nuts at all please"; k approve
sleep 8
echo "▶ 80 guests become 120 (revision): only the missing batches."; k guests 120
sleep 8
echo "▶ A working thermometer arrives (fault cleared): the caramel runs in one pass."; k thermometer
until uv run kitchen status 2>/dev/null | grep -q "chef .*done"; do sleep 2; done
uv run kitchen verify 2>/dev/null | tail -12
