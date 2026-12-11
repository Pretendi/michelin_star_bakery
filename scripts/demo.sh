#!/usr/bin/env bash
# The demo, one step at a time. Press Enter to fire the next event (or AUTO=1 to run on timers).
# Needs `uv run worker` and `uv run kitchen ui` running in other terminals.
set -euo pipefail
cd "$(dirname "$0")/.."
k() { uv run kitchen "$@" 2>/dev/null | tail -1; }
step() {
  echo; echo "▶ $1"
  if [[ "${AUTO:-}" == "1" ]]; then sleep "${2:-15}"; else read -r -p "  (Enter) "; fi
}
step "Order: a wedding croquembouche for 80. Ten agents fan out; most stop on purpose." 1
k order "Wedding croquembouche for 80"
step "Watch: oven contention, eggs depletion, the couple's ambiguity, gold leaf authority, the stuck thermometer (fault)." 35
step "Eggs arrive (depletion → wake the crème station; the filler then waits on cooling timers)." 1
k eggs
step "Crash the kitchen while agents are suspended and work is in flight." 8
k crash
step "Restart: \`uv run worker\` in the worker terminal (Nasiko restarts it for us). Same run, same waits." "${RESTART_WAIT:-30}"
step "The couple answers: it's an allergy (ambiguity → Front of house → Decorator)." 1
k couple "It's a severe nut allergy, nothing with nuts at all please"
step "The chef approves the gold leaf (authority)." 12
k approve
step "The guest count jumps to 120 (revision): only the missing batches are made." 8
k guests 120
step "A working thermometer arrives (fault cleared): the caramel starts and runs in one unbroken pass." 45
k thermometer
step "Done. Check the numbers on the page and in Diagrid." 40
k status
