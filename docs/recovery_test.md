# The recovery test

`CHAOS=1 AUTO=1 scripts/demo.sh`, with `scripts/supervise.sh` in another terminal. It plays the full scenario and kills the worker with an outside `kill -9` **three times**:

1. In the middle of an LLM call.
2. In the middle of a batch.
3. While every station waits.

It finishes with `kitchen verify`.

## Latest result: run `bake-c17442fe`, 2026-12-11 15:08–15:15, PASS

The three kills, as the script logged them:

```
kill -9 86830 (worker) at 15:08:53 · run bake-c17442fe · in flight: chef=thinking
kill -9 86958 (worker) at 15:10:01 · run bake-c17442fe · in flight: chef=working, filler=working
kill -9 87093 (worker) at 15:10:48 · run bake-c17442fe · in flight: chef=working
```

Around the second kill, `kitchen proof` read Diagrid's history: 8 completed steps before, 11 after. `kitchen proof --diff` reported:

```
diff vs 15:09:45: same run bake-c17442fe · 60 activities completed before · all still completed, same history ✓
```

The final check, `kitchen verify`:

```
verify bake-c17442fe · 120 guests
  ✓ Diagrid · order bake-c17442fe is COMPLETED
  ✓ same run · bake-c17442fe resumed after 3 restart(s)
  ✓ piped: batches [1, 2, 3, 4, 5, 6] = 1..6 for 120 puffs, none extra
  ✓ baked: batches [1, 2, 3, 4, 5, 6] = 1..6 for 120 puffs, none extra
  ✓ filled: batches [1, 2, 3, 4, 5, 6] = 1..6 for 120 puffs, none extra
  ✓ completed steps redone: 0 (in-flight steps re-run after a kill: 0, idempotent)
  ✓ authority: order gold leaf done once, only after gold_leaf_approved
  ✓ ambiguity: bake base done once, only after nut_policy_known
  ✓ non-suspendable caramel: cook caramel to 170°C done once, only after thermometer_ok + puffs_filled
  ✓ order of work: tower built after the caramel, chef finished last
PASS
```

## What each check means

- **Diagrid · COMPLETED:** the order's chef workflow finished in Diagrid, under the same instance ID it started with.
- **Same run, N restarts:** each worker start on an unfinished order is counted, and logged as a host failure.
- **Batches 1..n, none extra:** every batch exists exactly once for the final guest count, so nothing was made twice across the kills or the 80 → 120 revision.
- **Completed steps redone: 0:** a per-step log in the graph counts any start of a step that had already finished. A step that was *in flight* at a kill may run again; that's idempotent (`MERGE`), and it's reported separately.
- **Authority, ambiguity, caramel:** each action happened once, and only after the condition it waited on became true (timestamps in the graph).
- **Order of work:** the tower was built after the caramel, and the chef finished last.

## Known limit found by this test

Diagrid refuses events while no worker is connected, so the CLI's world events (the couple, a delivery) must be sent while the kitchen is up. The demo never sends them during a restart.
