# How self-termination works

This covers the mechanism that lets an agent stop on purpose, say exactly why, and be woken only when that reason goes away, using the same code path as a crash.

We didn't build a new durability engine; Dapr already provides durable waits. What we built is the mechanism on top of them. It has eight parts, followed by an honest split of what's ours and what's borrowed, and the gaps to know before judging.

---

## 1. Stopping is a typed result, not an error or a retry

Every station runs the same loop, `station_workflow` in `bakery/kitchen.py`:

```
loop:
  check = check_preconditions()           # graph query, 0 tokens
  if unmet: _suspend(...); continue
  output = <CrewAI turn as a child workflow>
  v = read_verdict(output)                # Done | Blocked(cls, needs, note)
  if blocked: _suspend(...); continue
  for step in plan_steps(): do_step(step)
  record_done()
```

An attempt has exactly two outcomes, `Done` or `Suspend(cls, needs, note)`. A suspension can come from two different places, and both end up on one code path, `_suspend` in `kitchen.py`:

- **From facts, in the graph:** contention, depletion, fault and dependency. These are physical facts ("is the oven free?") that one graph lookup can answer, so no LLM is involved.
- **From judgment, in the LLM:** ambiguity and authority. Only a model can read "No nuts please!" against an almond nougatine recipe and decide it shouldn't guess.

The graph check always runs first, and the LLM is only called once the graph says acting is physically possible. That's why a blocked agent spends zero tokens: it never gets as far as the model.

## 2. How a CrewAI agent says "I'm blocked" in a typed way

Diagrid's CrewAI runner only returns text (`AgentWorkflowOutput.final_response`), with no structured output. Two things fix that:

- **Two closing tools marked `result_as_answer=True`** (`report_done` and `report_blocked` in `bakery/crew.py`). Diagrid's agent loop checks that flag after each tool call and ends the agent's run right away, using the tool's return value as the final answer. So `report_blocked(cls, needs, note)` returns JSON, the loop stops, and that JSON becomes the turn's result.
- **The stop is a recorded step.** In Diagrid's history it appears as `execute_tool_activity: report_blocked` with its arguments. "The decorator stopped, and here's why" is an auditable event in the workflow history, not text the model wrote.

The model's answer isn't trusted as-is. `crew.verdict` checks three things:

1. `cls` must be one of the 8 classes.
2. Every name in `needs` must exist in the fixed list of conditions in `brigade.CONDITIONS`. A model can't invent a condition nobody will ever set, which would leave it waiting forever.
3. **The anti-spin rule:** if what it's waiting for is already true, the block is rejected.

The anti-spin rule came from a real bug. In the first full run, the decorator blocked on `couple_replied`, which was already true. That woke it instantly, it asked the LLM again, and it did this 19 times. That's the "spinning" failure from our own problem statement, and the validation now stops it.

If a check fails, or the LLM call itself fails, `house_rule` takes over. It's a fixed rule set: never guess on allergies, never spend over budget. When the model fails, the result is a safe stop rather than an unsafe action.

## 3. The agent has no tools that touch the world

This is the "safety from structure" claim, and it's literally true in the code: **the CrewAI agents' only tools are `report_done` and `report_blocked`.** They can't buy gold leaf, open the oven or pipe puffs.

The work happens in deterministic `do_step` activities, and those only run after the agent said "done" and the preconditions passed. The naive agent's drastic moves from the design doc (opening the oven door, buying the gold leaf anyway) aren't something we prompt against. They simply aren't actions the agent has.

## 4. What the agent is waiting for, in a form the world can match

A suspension stores what would unblock it as an OR of AND-groups of conditions. The design doc calls this a DNF; `bakery/dnf.py` holds the code. For example, `[["nut_policy_known"]]` means "this one thing", and `[["a","b"],["c"]]` means "(a and b) or c".

`world._suspend` writes that into the graph as edges:

```
(:Agent {state:'suspended', cls, note, needs:<json>, instance:<workflow id>})
   -[:WAITS_ON {term: i}]->(:Condition {name, value})
```

There's one edge per condition, and each edge carries the index `term: i` of the alternative it belongs to. That index is what lets a single query answer "which agents just became unblockable?".

Each condition has a **controller**: `(:Person|:Agent|:Machine)-[:CONTROLS]->(:Condition)`. That's how the graph says who is actually blocking whom. For example, the decorator waits on `nut_policy_known`, which Front of house controls. Front of house waits on `couple_replied`, which the couple controls. The chain of blame shows up as a path in the graph.

## 5. Waking exactly the right agents

Every change to the world goes through `_commit` in `bakery/world.py`. It sets the conditions, recomputes the conditions derived from batch counts, then runs the wake query:

```cypher
MATCH (a:Agent {state:'suspended'})-[w:WAITS_ON]->(c:Condition)
WITH a, w.term AS t, collect(c.value) AS vals
WHERE all(v IN vals WHERE v = true)
RETURN DISTINCT a.id, a.instance
```

This groups each agent's waits by alternative and returns the agents for which at least one whole alternative is now true. It's the formal model's "wake" step written as one query.

For each match, the code marks the agent `waking`, deletes its waits, and `kitchen._wake` sends a `wake` event to that agent's workflow instance.

Two details make this safe:

- **A wake means "check again", never "go ahead".** The woken workflow re-runs its precondition check and may suspend again. Activities can run more than once, and wake events can arrive twice or late. With re-checking, a duplicate wake costs one free graph query and nothing else.
- **No lost wake-ups.** There's a classic race. The station checks (oven busy). Then the oven frees up. Then the station records its suspension. The wake query ran before the suspension existed, so nobody wakes it. The fix: `world._suspend` re-checks whether the condition is already true right after writing it. Because every graph operation runs on one writer thread (section 8), writing the suspension and checking it happen together with nothing in between, so the race can't happen.

## 6. Each class maps to a Dapr wait

`_suspend` in `kitchen.py` picks the waiting mechanism. Waiting happens in our workflow code, never inside CrewAI:

| Class | How it waits | Why |
| --- | --- | --- |
| contention, depletion, ambiguity, authority, dependency on another station | `wait_for_external_event("wake")` | A person or station changes the world |
| dependency on elapsed time (cooling, chilling) | `when_all(create_timer(...))`, then the station sets the condition itself | Time passing is within the station's own authority |
| fault | `wait_for_external_event("wake", timeout=5s)`, then check again | A fault may be transient: retry on a timer, or wake early when the repair arrives |
| host failure | none: the runtime is the waker | A restart replays the workflow history |

Two details here were learned by running it:

- **Timers only start after the events.** The filler waited on `puffs_baked ∧ cream_cooked ∧ puffs_cooled ∧ cream_chilled`. The cooling and chilling conditions only start counting once everything else holds, and they're false until a timer sets them. So when the cream arrived, the wake query saw `puffs_cooled = false` and never woke the filler. The offline dry run caught this. Now `world._check` has the station wait on the event conditions first, and switches to timers only when nothing but timers remains.
- **Fault uses a timeout, not a race of two waits.** In the Dapr SDK, if you race "wake" against a timer and the timer wins, the abandoned wake-listener stays registered and swallows the next real wake. I read the SDK source: the timeout version of `wait_for_external_event` explicitly removes its listener when it times out, so that's what we use.

## 7. A crash is the same suspension, and why nothing runs twice

A suspended station isn't held in memory anywhere. It's a pending event or timer recorded in Diagrid's history. Killing the process loses nothing, because nothing lived only in the process.

On restart, Dapr replays each workflow function, and every finished activity returns its recorded result instead of running again. A station that was waiting on `wake` before the crash is waiting on `wake` after it, with the same instance ID.

Three things make that correct, not just plausible:

- **Workflow code is deterministic.** Graph access, clocks, sleeps, LLM calls and sending events all live in activities. The CrewAI input is built from static specs, so replay builds exactly the same thing.
- **The crash request mustn't crash the restarted process.** `kitchen crash` is an event handled by an activity that calls `os._exit(1)`. That activity never finished, so on restart Dapr runs it again, which would kill the new process too, forever. The guard compares the request's timestamp with `PROCESS_STARTED`: a process started after the request skips it. You can see that skip in the restart log.
- **A step can run twice, but its effect lands once.** The tricky case is a crash after `do_step` wrote its batch to the graph but before Dapr recorded the activity as finished. Dapr will run that activity again. Two things handle it:
  - Batches are written with `MERGE (b:Batch {id:'piped:3'})`, so writing batch 3 again changes nothing.
  - `plan_steps` works out which batches are missing from the graph, rather than counting how many steps have run.

  The "step runs" counter deliberately does count re-runs, so the page tells the truth.

**The revision is the same idea.** "All puffs piped" isn't stored as a flag. `_refresh_derived` computes it from the batch count against the target. Changing the order from 80 to 120 guests changes the target, so those conditions become false again by themselves.

The chef then starts new runs for the piper, oven and filler with versioned instance IDs (`…-choux_piper-r2`), and `plan_steps` returns only batches 5–6. The caramelier never started, because its preconditions (thermometer plus every puff filled) were never all true. Nothing was wasted.

## 8. One writer thread holds it together

Relate has two hard limits, both confirmed by testing:

- A database handle only works on the thread that opened it.
- Another process can't open the file while this one has it, not even read-only.

`bakery/world.py` turns that into a design feature: **every graph operation is queued to one writer thread** (`_loop`, called through `call()`). That gives us:

- The atomic suspend-and-check from section 5. Nothing can happen between writing the suspension and checking it.
- A single, ordered history of world changes (the "expediter" in the design doc).
- After every change, an export to `web/graph.json` (temp file, then rename), which the page polls. Because the page reads that file and not Relate, the picture stays up while the worker is dead.

---

## Evidence from the first full run (`bake-454bfd85`, 2026-12-11 13:49–13:53)

- **All 8 classes fired:**
  - **Contention:** the decorator waited for the oven.
  - **Depletion:** the crème station waited for eggs.
  - **Dependency:** the filler waited on the cooling and chilling timers.
  - **Authority:** the Pantry's LLM decided on its own to block: "The $200 gold leaf exceeds the $60 remaining budget and requires the chef's approval."
  - **Ambiguity:** the decorator's LLM decided on its own to block: "The no-nuts request conflicts with the almond nougatine base; ask the couple before proceeding."
  - **Fault:** the caramelier retried on a timer until the new thermometer arrived.
  - **Revision:** the guest count went from 80 to 120.
  - **Host failure:** the worker was killed while 6 stations were suspended and the filler was mid-timer, then restarted. The same run resumed, and every suspended station was still waiting on the same thing. A second restart later (to load a fix) resumed again.
- **No work redone:** across two process kills, 6 batches each were piped, baked and filled, and each batch station ran exactly 6 batch steps.
- **Diagrid:** run `bake-454bfd85` shows `status: completed`, with the finished croquembouche for 120 guests as its output.

## What's ours and what's borrowed

- **Borrowed:**
  - From Dapr/Diagrid: durable waits, timers, replay, child workflows.
  - From Diagrid's runner: the CrewAI agent loop, with each LLM and tool call as its own durable step.
  - From the starter: the Nasiko wiring (A2A server, traceparent propagation, resumable tasks).
- **Ours:**
  1. Agents stop with a typed, validated reason, through the closing-tool trick. A recorded tool call becomes the suspension.
  2. Their only tools report; the world is changed by separate deterministic steps.
  3. Stops based on facts (free, before the LLM) and stops based on judgment (from the LLM) share one code path.
  4. The wake index: a graph of agents waiting on conditions, plus a query that wakes exactly the agents that can now proceed, with no lost wake-ups.
  5. The mapping from the 8 classes to Dapr waits, including the timer and timeout gotchas.
  6. A deliberate stop and a crash are the same continuation in Diagrid's history. The crash guard and idempotent world writes are what make that true in practice, not just in theory.

## Gaps you should know before judges ask

Since this was written:
- Each fault retry is counted once per suspension (a retry counter, not new suspensions).
- **Discharge is live** on every LLM stop: a station can never wait on what it controls itself. This caught a real deadlock, where the oven waited on the oven it held.
- Every suspension is logged in the graph.
- A worker restart on an unfinished order is logged as a host failure.

Still open:

- **The DNF algebra isn't wired in yet.** `product`, `union`, `discharge` and `cheapest` exist and are pure, but nothing combines the children's blocks up to the chef. So the root-level "this is what only people can provide" isn't computed live. Station needs are currently one AND-group, except when the LLM returns alternatives.
- **The class comes from the first unmet condition.** That's a heuristic: a station blocked on both a fault and a dependency reports whichever it checks first.
- **The wake query can't see derived conditions until they're recomputed.** Every write path calls `_refresh_derived`, but any new write path has to do the same.

Closing the first gap is about 30 lines. When a station suspends, combine its needs with its siblings' at the chef, remove what the chef can grant itself, and show the cheapest set of human asks in the sidebar. That turns "8 classes, 1 mechanism" into "and the system tells you the single cheapest thing a person can do to unblock the whole tower."
