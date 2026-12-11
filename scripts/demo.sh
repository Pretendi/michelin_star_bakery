#!/usr/bin/env bash
# The demo, one step at a time. Press Enter to fire the next event (or AUTO=1 to run on timers).
# Needs `scripts/supervise.sh` (restarts the worker after each kill) and `uv run kitchen ui` in other terminals.
# CHAOS=1 adds two more kills: one mid-LLM-call, one while everything waits. The run must still verify.
set -euo pipefail
cd "$(dirname "$0")/.."
k() { uv run kitchen "$@" 2>/dev/null; }
step() {
  echo; echo "▶ $1"
  if [[ "${AUTO:-}" == "1" ]]; then sleep "${2:-15}"; else read -r -p "  (Enter) "; fi
}
restart_gap() {
  echo "  While the worker is down, Diagrid still holds every workflow as RUNNING:"
  sleep 6
  diagrid workflow list --id "${DAPR_APP_ID:-michelin-brigade-dev}" --status running 2>/dev/null | awk 'NR>1' | wc -l | xargs echo "  running workflows, no process alive:"
  echo "  waiting for the restart…"
  until uv run kitchen status 2>/dev/null | head -1 | grep -q "kitchen UP"; do sleep 2; done
  sleep "${SETTLE:-4}"
}

step "Order: a wedding croquembouche for 80. Ten agents fan out; most stop on purpose." 1
k order "Wedding croquembouche for 80" | tail -1
if [[ "${CHAOS:-}" == "1" ]]; then
  step "CHAOS: kill the kitchen in the middle of an agent's LLM call." 1
  k kill thinking | tail -1; restart_gap
fi
step "Watch: oven contention, eggs depletion, the couple's ambiguity, gold leaf authority, the stuck thermometer (fault)." 30
step "Eggs arrive (depletion → wake the crème station; the filler then waits on cooling timers, then fills)." 1
k eggs | tail -1
step "Proof before the kill: completed steps, from Diagrid's history." 1
k proof | tail -14
step "Kill -9 the kitchen from outside, mid-batch (the filler is filling)." 1
k kill working filler | tail -1
restart_gap
step "Same run, from saved state: every step completed before the kill is still completed." 1
k proof --diff | tail -3
step "The couple answers: it's an allergy (ambiguity → Front of house → Decorator)." 1
k couple "It's a severe nut allergy, nothing with nuts at all please" | tail -1
step "The chef approves the gold leaf: the run paused for human approval and resumes the same instance." 12
k approve | tail -1
if [[ "${CHAOS:-}" == "1" ]]; then
  step "CHAOS: kill again, while the stations wait." 10
  k kill suspended | tail -1; restart_gap
fi
step "The guest count jumps to 120 (revision): only the missing batches are made." 8
k guests 120 | tail -1
step "A working thermometer arrives (fault cleared): the caramel starts and runs in one unbroken pass." 50
k thermometer | tail -1
step "Did it finish correctly?" 45
until uv run kitchen status 2>/dev/null | grep -q "chef .*done"; do sleep 3; done
k verify
