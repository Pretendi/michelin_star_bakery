# Implementation Plan v01: Agents That Know When to Quit

Companion to `design_doc_v01.md`. That doc covers *what* and *why*; this one covers *how* and *in what order*. Nothing here is built yet. Review it before we start coding.

---

## 0. Where we actually are (13:10)

| Fact | Consequence |
| --- | --- |
| Submission closes **16:00**. That leaves **~2h50m**. | The timeline in §9 runs to 16:00. |
| Repo has only the design doc and an **empty `.venv` on Python 3.15** | Python 3.15 is very new, and `dapr`, `crewai` and `pydantic-core` may not ship wheels for it. **Recreate the venv on 3.12 with `uv`.** |
| No `dapr` or `diagrid` CLI installed; Docker, Node and uv are present | Installing these is part of the first pass. The sample repo will show which runtime setup it expects. |

**Guiding rule: build the whole stack in one pass, then iterate against reality.**
- First pass: write every layer for real. That means Diagrid/Dapr workflows, CrewAI crews for the agents, LLM calls routed through Nasiko, a Relate world graph and the NVL page. All 10 agents and all 8 interrupt classes go in from the start. No stubs that we'd come back and replace.
- Then run the full demo scenario and fix whatever breaks, layer by layer. Integration problems show up in the first run, not the third.
- **Fallbacks are written down (§10) but not built.** We only reach for one if a layer is still blocked after a hard timebox.

---

## 1. Key decisions (proposed; please confirm or push back)

1. **One worker process hosts every workflow and activity.** That covers all 10 agents. Relate (Neo4j's embedded graph) allows one writer per process, so the worker owning the `.rl` file meets that by construction. Killing that single process is the crash.
2. **One generic node workflow, ten configs.** All agents except the Chef run the same `node_workflow` loop, parameterised by a `NodeSpec`. That gives one code path, which *is* the "1 mechanism" claim, and makes it far less work to write.
3. **Wake means "re-check", not "proceed".** The only event a suspended node ever receives is `wake`. On wake it re-runs its precondition check and may suspend again. Spurious or duplicate wakes (at-least-once!) are therefore harmless, which removes a whole class of bugs.
4. **CrewAI runs inside an activity, not as a child workflow.** This settles the open mentor question. Suspension must live in *our* workflow anyway (design rule), and an activity is the simplest place a crew can sit. If Diagrid's runner turns out to make child workflows trivial, that's a bonus, not a dependency.
5. **Every agent is a real CrewAI agent, but no LLM runs while blocked.** Each of the 10 has a persona and a task with `output_pydantic=Outcome`. Its preconditions are checked in Relate first (Cypher, 0 tokens), and the crew only runs when they pass or when the situation is ambiguous. So "0 tokens while blocked" holds for every agent, not only because most of them are deterministic. The LLM's `Outcome` drives the suspend; the scripted run makes sure each class gets triggered.
6. **The world graph is Relate (embedded, a `.rl` file), and the NVL page reads a snapshot that outlives the worker.** After every committed write, the worker exports the graph to `web/graph.json` (write to a temp file, then rename, so the page never reads a half-written file). A separate static server, `python -m http.server`, serves the page and that file. **When the worker is killed, the page stays up** and shows the last committed state with a "runtime offline" badge: agents still suspended, still waiting on the same conditions. That shows our thesis more clearly than a dark screen. If Relate turns out to allow a read-only second process, the page can read the `.rl` file live instead; the sample repo or a mentor answers that. Writes go only through worker activities (idempotent `MERGE`), so Dapr history and the graph stay in agreement.
7. **The demo is driven step by step by a presenter script** (press Enter to fire the next world event), not a timed autoplay. That's safer live and doubles as the video recorder.

---

## 2. Architecture as built

```
 ┌────────────── worker process (python -m bakery.worker) ───────────────┐
 │                                                                       │
 │  Dapr WorkflowRuntime                                                 │
 │    chef_workflow  ──call_child_workflow──▶  node_workflow × 9         │
 │         ▲  wait "world" events                  │ loop: check → act   │
 │         │                                       │       or suspend    │
 │  Activities (all nondeterminism lives here)     ▼                     │
 │    check_preconditions   record_suspend   do_step   attempt_llm       │
 │    commit_world_event → wake_query → raise "wake" on matched nodes    │
 │                     │                                                 │
 │              world.py (Relate, only writer, MERGE)                    │
 │                                                                       │
 │              └─ after each commit → web/graph.json (atomic rename)    │
 └───────────────────────────────────────────────────────────────────────┘
        ▲ raise_workflow_event("world", …)            ▲ poll graph.json 500ms
        │                                             │
 bakery.sim CLI (couple, supplier, chaos)        web/index.html (NVL)
```

Runtime: **Diagrid Catalyst** if the event's starter repo uses it (the design doc mentions `diagrid whoami`), otherwise local `dapr init` on Docker. The worker code is the same either way; only the connection config changes. *Need from you: which one, and the starter repo if there is one.*

---

## 3. Data model

### 3.1 Conditions (atomic, boolean, each with a controller)

| Condition | Controller | Set true by |
| --- | --- | --- |
| `oven_free` | Oven agent | Oven finishing a bake slot |
| `eggs_in_stock` | Egg supplier (sim) | `sim deliver eggs` |
| `thermometer_ok` | Equipment supplier (sim) | `sim deliver thermometer` (also a timer retry) |
| `nut_policy_known` | Couple (sim, via FOH) | `sim couple "allergy, no nuts at all"` |
| `gold_leaf_approved` | Chef de cuisine (via presenter) | `sim approve gold_leaf` |
| `puffs_cooled`, `cream_chilled` | Timer | Durable timer in the node itself |
| `puffs_baked`, `puffs_filled`, `tower_assembled`, … | The producing agent | That agent's `Done` |
| `humidity_ok` (stretch) | World (sim) | `sim weather dry` |

Quantities (eggs on hand, puffs piped, target count) live as properties in the graph. Conditions such as `puffs_piped_enough` are evaluated predicates over them, so a revision (80 → 120) automatically makes that condition false again.

### 3.2 Suspension payload (the formal model, in code)

```python
class Outcome(BaseModel):            # also CrewAI's output_pydantic
    kind: Literal["done", "suspend"]
    cls: SuspendClass | None         # one of the 8
    needs: list[list[str]]           # DNF: OR of ANDs of condition names
    note: str                        # human-readable "what would unblock me"
```

`dnf.py` holds `product`, `union`, `minimize` and `discharge(authority)` as pure functions with unit tests (~60 lines). The minimum scope uses `minimize` only. Propagation to the root and min-cost asks are stretch goals, but the payload has the right shape from the start, so adding them later is cheap.

### 3.3 Graph schema (Relate, Cypher)

```
(:Agent {id, role, state, cls, note})            state ∈ working|suspended|done
(:Condition {name, value, controller})
(:Agent)-[:WAITS_ON {term}]->(:Condition)        one edge per condition per DNF term
(:Agent)-[:CHILD_OF]->(:Agent)
(:Resource {name})-[:HELD_BY]->(:Agent)          oven
(:Batch {id, kind, n})-[:MADE_BY]->(:Agent)      puffs piped/baked/filled; MERGE on id
(:Order {id, guests, target_puffs, version})
```

**Wake query:** after a condition flips, find suspended agents with some term whose conditions are now all true:

```cypher
MATCH (a:Agent {state:'suspended'})-[w:WAITS_ON]->(c:Condition)
WITH a, w.term AS t, collect(c.value) AS vals
WHERE all(v IN vals WHERE v = true)
RETURN DISTINCT a.id
```

Every write is a `MERGE` on a stable key: agent id, condition name, `batch:{agent}:{n}`. That keeps a retried activity idempotent. **"No puff piped twice" is visible in the graph as a batch count, not just claimed.**

`world.py` is the only module that touches Relate. It serialises writes with a lock, because activities run on a thread pool. The wake, bottleneck (in-degree of `WAITS_ON` per controller) and deadlock (cycle) queries live there too.

---

## 4. Workflows

### 4.1 `node_workflow(spec)`, used by 9 agents

```
input: NodeSpec{id, role, preconds (DNF), steps[], suspendable, llm: bool, wait_policy}
loop:
    unmet = call_activity(check_preconditions, spec)          # Cypher, 0 tokens
    if not unmet and spec.llm:
        outcome = call_activity(attempt_llm, spec)            # CrewAI; may still Suspend (ambiguity)
    if unmet or outcome.suspend:
        call_activity(record_suspend, id, cls, needs)         # WAITS_ON edges, state=suspended
        wait per class:
            event classes   → wait_for_external_event("wake")
            timer classes   → create_timer(d)                 # dependency: cool/chill
            fault           → when_any(create_timer(retry), wake)
        continue
    for i, step in enumerate(spec.steps[done_so_far:]):       # each step is its own activity
        call_activity(do_step, id, i)                         # → completed steps come from history on replay
    call_activity(record_done, id)
    return Done
```

- Workflow code is free of clocks, randomness, I/O and LLM calls. Time comes from `ctx.current_utc_datetime` only.
- **Non-suspendable** (`suspendable=False`, the Caramelier): the precondition check must pass for *all* conditions, including ones normally waited on later, before the first step. After that the step loop runs straight through without checking again.
- Multi-step agents (Choux piper: batches of 20) create one activity per batch. That's what makes "completed steps not re-run" show up in Diagrid's history.

### 4.2 `chef_workflow(order)`

1. Activity: seed graph (order, agents, conditions, initial egg count of 12).
2. Fan out 9 `call_child_workflow(node_workflow, spec, instance_id=f"{run}-{role}")`. Deterministic instance IDs give "same instance IDs after restart" for free and make the sim CLI easy to target.
3. Loop: `when_any([*pending_children, wait_for_external_event("world")])`
   - **World event** → activity `commit_world_event` (set condition / update order) → activity `wake_matching` (wake query + `raise_workflow_event(id, "wake")` for each match).
   - **Revision event** (`guests=120`) → `attempt_llm` replan (stretch: the LLM explains; the arithmetic is deterministic) → bump `order.target_puffs` → if the piper is already done, start `"{run}-choux_piper-delta"` for the difference only.
   - **Child done** → `record_done`, run the wake query (downstream dependencies such as `puffs_baked` → Filler).
4. All children done → `Done`, final stats activity.

⚠️ **Risk to verify in hour 1:** can the Python SDK re-pass still-pending child tasks into a later `when_any`? If not, fallback: the chef doesn't await children at all. Children raise `"world"` events on the chef when they finish (from an activity), and the chef just loops on `"world"` events until every agent is done.

### 4.3 Crash and recovery

- `make crash` → `kill -9` the worker. `make worker` → restart with the same app ID.
- Dapr replays: completed activities return from history, in-flight activities are retried (idempotent MERGE), and suspended nodes go straight back to waiting on the same event or timer.
- On startup, the worker writes `Condition{process_alive}` true, so the page can show "suspended on process_alive" ↔ restored. (The model's view of a crash: the runtime is the controller.)

---

## 5. The scripted scenario: 8 classes mapped to triggers

| # | Class | Agent | Condition | Trigger (who flips it) | Waker primitive |
| --- | --- | --- | --- | --- | --- |
| 1 | Dependency | Filler | `puffs_cooled ∧ cream_chilled` | Durable timers (8 s, 12 s) | `create_timer` |
| 2 | Contention | Decorator (nougatine) | `oven_free` | Oven finishes choux bake | `wake` from chef |
| 3 | Depletion | Pantry / Crème | `eggs_in_stock` | `sim deliver eggs` | `wake` |
| 4 | Ambiguity | Decorator | `nut_policy_known` | LLM suspends; `sim couple "..."` → FOH LLM types it | `wake` |
| 5 | Host failure | all | `process_alive` | `make crash` / `make worker` | restart + replay |
| 6 | Authority | Pantry (gold leaf, +$140) | `gold_leaf_approved` | `sim approve gold_leaf` | `wake` |
| 7 | Revision | Chef | `order.version` | `sim guests 120` | `world` event → replan |
| 8 | Fault | Caramelier | `thermometer_ok` | timer retries fail, then `sim deliver thermometer` | `when_any(timer, wake)` |

The order follows the design doc's demo script. The crash lands after step 4, when Pantry, Decorator and Crème are suspended and the Filler is in a timer (or mid-batch). That earns the multi-agent recovery bonus by construction.

---

## 6. LLM layer (CrewAI) and Nasiko

- `agents/llm.py` defines `attempt_llm(spec, situation) -> Outcome`. It builds a one-agent, one-task crew per call with `output_pydantic=Outcome`. The persona and `expected_output` come from `NodeSpec`.
- Decorator: given order notes ("no nuts") + recipe (almond nougatine base) → must return `Suspend(ambiguity, [["nut_policy_known"]])`. Few-shot it so the result is reliable. **Deterministic guard:** if the LLM fails or times out, the activity returns that same suspend. The demo never depends on a model being right.
- FOH: free text from the couple → `{condition: nut_policy_known, value, detail: "allergy"}`.
- Chef: revision explanation text only; the numbers are computed in code.
- **Nasiko:** route the LLM client's base URL through the Nasiko proxy (config only, if it works as described). Hard cutoff: **if it isn't tracing by 15:15, fall back** to our own token ledger written by `attempt_llm` into the graph, and say so in the README.
- Model: a small, fast model (Haiku-class) for all three. Model choice goes in `.env`.

---

## 7. Visual: NVL page

- `web/index.html`, a single static file: `@neo4j-nvl/base` from a CDN (pinned version), polling `graph.json` every 500 ms. It stays live while the worker is dead; a heartbeat timestamp in the JSON going stale shows the "runtime offline" badge.
- Styling: agents are coloured by state (working = amber, suspended = blue with a class badge, done = green), conditions are small grey/green pills, people are a distinct shape, and `WAITS_ON` edges are dashed.
- Worker down → fetch fails → page shows a "kitchen offline: process_alive = false" overlay. Restart → the identical graph returns.
- Fallback if NVL won't load from a CDN without a bundler: Cytoscape.js (no build step). Timebox: 20 minutes.

---

## 8. Repo layout

```
bakery/
  worker.py          # registers workflows/activities, starts runtime + HTTP
  workflows.py       # chef_workflow, node_workflow (deterministic only)
  activities.py      # every side effect
  specs.py           # 10 NodeSpecs: the brigade as data
  world.py           # Relate writes + wake/bottleneck/deadlock queries + graph.json export
  dnf.py             # product/union/minimize/discharge (+ tests)
  llm.py             # CrewAI crews, Outcome model, Nasiko wiring
  sim.py             # CLI: deliver/couple/approve/guests/crash helpers
web/index.html
scripts/demo.sh      # presenter script: Enter → next event
tests/test_dnf.py, tests/test_replay_smoke.py
Makefile             # setup, runtime, worker, crash, demo, ui
README.md
```

---

## 9. Timeline (to 16:00)

| Until | Phase | What happens |
| --- | --- | --- |
| **14:00** | **Full build** | **You:** bring in the sample repo and Nasiko details, and run the installs I hand you (uv 3.12 venv, Dapr/Diagrid CLI). **Me, at the same time:** all code from §8, built on the sample repo's conventions: both workflows, all activities, 10 CrewAI agents, the Relate world, the sim CLI, the NVL page, the presenter script. The DNF algebra and humidity are included, since they're cheap once the payload exists. |
| **14:45** | **First contact + iterate** | Run `make demo` end to end and fix in the order things break. Expected hot spots: Dapr SDK specifics (`when_any`, child IDs, raising events from activities), CrewAI's structured output, Nasiko proxy config, NVL loading from a CDN. |
| **15:10** | **Crash hardening** | Kill at the scripted point, 3 times in a row. Same instance IDs each time, batch counts unchanged, suspended agents still suspended in NVL during the outage. **Feature freeze.** |
| **15:35** | **Docs + video** | README (prereqs, run, kill/restart, finding instance IDs, known limits), public repo, recorded run with the Diagrid console and NVL side by side |
| **15:50** | **Submit** | "Entered for judging" confirmed, with 10 min of buffer |

**Hard timeboxes during iteration:** any single layer stuck for >20 min switches to its fallback in §10. **Never compromised:** the crash landing on suspended agents, same instance IDs, idempotent batches.

---

## 10. Risks and mitigations

| Risk | Mitigation |
| --- | --- |
| Python 3.15 wheels missing | Use a 3.12 venv via uv (step 1) |
| Runtime setup eats the first hour | Spike first, 35-min timebox; then ask a Diagrid mentor rather than keep pushing alone |
| Nondeterminism in workflow code breaks replay | All of it goes in `activities.py`; replay smoke test (kill/restart) runs after every major change |
| `when_any` over re-used pending tasks unsupported | Event-driven chef fallback (§4.2) |
| Relate API / Cypher-subset gaps | `world.py` is the only module that touches it; rewrite the gap in plain Python over the same data |
| Nasiko proxy won't route CrewAI's LLM calls | CrewAI's own token usage, logged per call into the graph as a ledger |
| NVL won't load from a CDN without a bundler | Cytoscape.js against the same Cypher query |
| Duplicate wake events / retried activities | Wake = re-check; MERGE on stable keys |
| LLM flakiness live | Deterministic guard returns the scripted outcome; temperature 0 |
| Live demo timing | Timers in seconds; presenter-paced script; recorded backup |

---

## 11. Questions for you before we code

1. **Runtime:** is there an event starter repo / Catalyst project to use, or do we use local `dapr init`?
2. **Graph:** Relate is the store and NVL draws the picture. Confirmed.
3. **Nasiko:** do you have access set up, and does it proxy Anthropic, OpenAI or both? Which LLM provider and key are we using?
4. **Team:** solo. We split the work as you on setup and keys, me on code, running in parallel (see §9).
5. **Decisions §1:** OK with CrewAI-as-activity and wake-means-recheck?
