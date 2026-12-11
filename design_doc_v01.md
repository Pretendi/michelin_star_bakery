# Agents That Know When to Quit

michelin\_star\_bakery · Durable Agents Hack Day · Dec 11, 2026 · @Paul Seufert

## Summary

The hackathon asks for agents that won't quit. We build agents that **know when to quit**: when a node lacks what it needs, it suspends itself on purpose and says exactly what would unblock it, instead of spinning, retrying blindly, or taking a drastic action. A process crash is treated as the same thing, a suspension whose handler is the runtime. One durable mechanism (Diagrid / Dapr workflows waiting on events and timers) handles both, so recoverability turns interruption from a failure into a tool.

**Scope, in one line:** *8 classes of interruption, 1 mechanism, 0 work lost.* One run shows every precondition class at least once, the crash included, all handled by the same suspend and resume path, rendered live as a graph.

Demo domain: a 10-agent pastry brigade building a wedding croquembouche, where the caramel cannot be paused once it starts.

## Problem statement

**User:** teams running agents inside operations that share scarce resources with people: kitchens, factories, warehouses, clinics, IT and procurement desks. The person who feels the pain is whoever owns the agent fleet's reliability and bill.

**What fails today:** real tasks are often impossible *right now* (the car is out, the oven is full, approval hasn't come). An agent that can't tell "impossible now" from "try harder" does one of three bad things:

- **Spins:** retries, re-plans and polls, burning tokens and compute while nothing can change.
- **Escalates badly:** takes a drastic action to force progress (grabs a resource it doesn't own, substitutes an ingredient without asking).
- **Dies silently:** a crash or timeout loses the run, and finished work is redone on restart.

**Cost of a failed run, which we will measure rather than assert (via Nasiko):**

- Tokens and wall-clock spent while blocked: naive agent vs ours (target: ours \~0).
- Steps and tokens redone after a crash: naive vs ours (target: 0 completed steps re-run).
- Unsafe actions taken while blocked: naive vs ours (target: 0, enforced by the action space).

Open question: put a dollar figure on it by pricing the measured tokens at list rate and scaling to a fleet (e.g. N agents × blocked-hours per day).

## The inversion: interruption as a tool

**Thesis:** *Once we can safely recover agents, we can safely kill agents.* Recoverability is not a fix but an enabler, the way brakes are what let a car go fast.

The event frames interruption as an obstacle that durable execution helps you survive. We invert it, Rilke-style: because a durable run can be paused and resumed at no cost, stopping becomes the agent's most useful move, not its failure mode.

- **Interruption is an output.** "I can't proceed, and here is exactly what would let me" is more valuable than a wrong answer or an endless retry loop. It fails loud, upward, with structure.
- **Waiting is free.** A Dapr workflow suspended on an event holds no process memory and spends no tokens; it is only history in a state store. So an agent that waits for hours costs nothing, which makes deliberate stopping economically rational.
- **Crash and choice are the same thing.** A deliberate stop and an unplanned crash both suspend a continuation. They differ only in who starts it (agent vs world) and who handles it (parent, person, or runtime). One mechanism, one code path, one story.
- **The action space excludes drastic moves.** A node cannot seize a resource it does not control; its only options are act within its authority, or suspend and ask. Safety comes from structure, not from prompting.

One-line pitch: *"Durable execution doesn't just let agents survive interruptions. It lets them choose them."*

## Formal model

Every agent node is a durable workflow that either finishes or suspends with a minimal statement of what would unblock it; parents combine and discharge those statements; a graph index wakes exactly the nodes whose statements become satisfiable.

**Conditions.** A finite set C of atomic conditions about the world (`oven_free`, `eggs_in_stock`, `customer_confirmed_nut_free`, `process_alive`). Each condition has a controller: a person, an agent, a timer, or the runtime.

**Node.** A task T = (P, Q, A): precondition P ⊆ C, postcondition Q, and authority A ⊆ C (the conditions T may establish itself).

**Attempt.** Running a node returns one of two outcomes:

```latex
\mathrm{attempt}(T) \in \{\ \mathrm{Done}(Q),\ \ \mathrm{Suspend}(D)\ \}, \qquad D = \bigvee_i \bigwedge_{c \in S_i} c
```

D is a monotone DNF over unmet conditions: each term S\_i is a minimal set whose satisfaction would let T proceed. Example: `{car} ∨ {walk_time, dry_weather} ∨ {delivery_fee}`.

**Propagation.** A parent with children that must all finish (AND) is blocked by the product of their DNFs; with alternatives (OR) by the union. Both are then minimized (drop any term that contains another).

```latex
D_{\wedge} = \min\Big(\prod_k D_k\Big), \qquad D_{\vee} = \min\Big(\bigcup_k D_k\Big)
```

**Discharge.** Before passing D upward, a parent removes every condition in its own authority A (it satisfies them itself). What reaches the root is exactly what only people can provide. Choosing which to ask for is a weighted min-cost term: pick the term S\_i minimizing the sum of its conditions' costs.

**Wake.** Each suspended node is indexed in the graph by its terms. When a condition becomes true, one query returns the nodes with a term now fully satisfied, and only those get an external event. Cycles in the wait-for graph are deadlocks; high in-degree controllers are bottlenecks.

**Crash.** A process crash is `Suspend({process_alive})`, controlled by the runtime. Its waker is a restart, and replay of the workflow history resumes the node with completed steps returned from storage.

**Taxonomy of suspensions.** Every suspension answers one question: which precondition of acting is false? There are eight kinds, each with one waker, and every waker is a single Dapr primitive (an external event, a durable timer, or the first of both).

| Class | What is false | Croquembouche | Business | Waker |
| --- | --- | --- | --- | --- |
| Contention | The resource exists, but someone else holds it | Oven busy with choux | Shared GPU cluster, locked record, a specialist's calendar | Release event |
| Depletion | A consumable has run out | Eggs | Inventory, API quota, license seats, budget | Replenish event |
| Fault | A tool or system it depends on is broken | Thermometer stuck | API outage, rate limit, flaky integration | Timer (transient) or repair event |
| Ambiguity | It does not know enough to act correctly | "No nuts?" | Unclear spec, missing customer data, conflicting records | Answer event |
| Authority | It could act, but is not allowed to | Gold leaf over budget | Spend over threshold, irreversible action, policy exception | Approval event |
| Dependency | Upstream work or elapsed time is not done | Cream chilling, puffs cooling | Another team's deliverable, settlement window, SLA wait | Completion event or timer |
| Revision | The goal itself changed | 80 guests become 120 | Scope change, cancelled PO, new requirements | Change event, then replan |
| Host failure | The agent's own executor died | Expo tablet reboots | Pod eviction, deploy, OOM, spot reclaim | Restart and history replay |

The classes group by what they are about: contention, depletion and fault concern the world's capacity; ambiguity and authority concern the agent's standing; dependency concerns time; revision concerns the goal; host failure concerns the agent itself. A token budget is just a consumable, so it is depletion, not a special case.

Revision is the one class that invalidates the postcondition instead of a precondition, so it can discard work; durable history tells the planner which finished work is still reusable. Host failure is the one class no person is ever asked about, which is why crashes and deliberate stops can share a single mechanism.

Slide mnemonic: *Is it free? Is there any? Does it work? Do I know? May I? Is it time? Is it still wanted? Am I alive?*

## Domain: a wedding croquembouche

michelin\_star\_bakery's brigade builds a croquembouche for a wedding: a cone-shaped tower of cream-filled choux puffs glued with caramel and finished with spun sugar. It is highly parallel (choux, pastry cream, caramel, decoration, assembly), and it has one property that makes the thesis vivid: **caramel cannot be paused**. Once it is on the heat it must be used within minutes, so some tasks must never start until every precondition is guaranteed.

**The brigade (10 agents, each its own durable workflow and instance ID):**

1. **Chef de cuisine:** orchestrator, handler, and the single writer to the graph (the expediter at the pass).
2. **Choux piper:** pipes the puffs.
3. **Oven:** schedules bake slots and releases `oven_free`.
4. **Crème pâtissière:** cooks and chills the pastry cream.
5. **Filler:** fills cooled puffs with chilled cream.
6. **Caramelier:** makes the caramel; non-suspendable once started.
7. **Assembler:** builds the tower on the cone.
8. **Decorator:** spun sugar, flowers, gold leaf.
9. **Pantry:** stock, budget and deliveries.
10. **Front of house:** the couple's proxy; raises questions and changes.

**One failure per class.** Each row shows the drastic move a naive agent would make, which is what sells the inversion in the video.

| Class | Agent | What goes wrong | Naive agent's drastic move | Our graceful quit and wake |
| --- | --- | --- | --- | --- |
| Contention | Decorator | Choux must bake undisturbed for 20 minutes; the Decorator wants the oven for the nougatine base | Opens the oven door; 60 puffs deflate | Suspends on `oven_free`, released when the choux come out |
| Depletion | Pantry | Choux and pastry cream both need eggs; one dozen left | Both split the eggs; both batches fail | Suspends on an egg delivery; the chef allocates the eggs on hand |
| Fault | Caramelier | The candy thermometer is stuck at 140°C; caramel needs about 170°C | Starts anyway, guesses by eye; burnt or sticky caramel, the tower slides | Never starts. Retries on a timer, waits for a replacement-thermometer event |
| Ambiguity | Decorator | "No nuts" on a tower that traditionally sits on almond nougatine: allergy or preference? | Picks one; possibly an allergen on a wedding table | Suspends on the couple's answer |
| Authority | Pantry | Gold leaf is $140 over the ingredient budget | Buys it, or swaps in gold paint | Suspends on the chef's approval |
| Dependency | Filler | Warm puffs plus cream make soggy puffs; the cream needs a 2-hour chill | Fills early to save time; the tower slumps | Suspends on two durable timers (seconds in the demo) |
| Revision | Chef de cuisine | Guest count jumps from 80 to 120 the morning of the wedding | Starts over, or ignores it | Replans; finished puffs kept from history, only the delta piped; caramel not started, so nothing wasted |
| Host failure | Assembler and all | The expo tablet reboots mid-run | Run lost; 200 puffs re-piped | Same runs resume; waiting agents still waiting on the same things; no puff piped twice |

**Bonus ambient condition:** spun sugar weeps in humid air, and it rains on wedding days. The Decorator can suspend on `humidity < 60%`, a dependency on the world rather than on a person.

Simulated people (the couple, the egg supplier, the equipment supplier) are a small CLI that raises external events, so the demo is deterministic and repeatable.

## Architecture

Four layers, each answering one question; the [architecture diagram](https://claude.ai/artifact/Xnzf3dhvLUo93HFs4Wcy4P) shows the suspend path end to end.

| Layer | Tool | Answers | Role here |
| --- | --- | --- | --- |
| Control flow | Diagrid / Dapr Workflows | Where are we? | Parent and child workflows, `wait_for_external_event`, durable timers, `when_any`, replay after crash |
| Judgment | LangGraph or CrewAI (via Diagrid's runner) | What should I do, or what am I missing? | Runs inside activities; returns `Done` or `Suspend(D)` |
| World state | Relate (embedded graph, Cypher) | What is true, and who waits on whom? | Resources, holders, `WAITS_ON` edges, wake query, deadlock and bottleneck queries |
| Evidence | Nasiko | What actually ran, and what did it cost? | Every LLM call proxied and traced; before/after token counts |

**Graph schema (first cut):** `(:Task)-[:NEEDS {term}]->(:Condition)<-[:CONTROLS]-(:Person|:Agent|:Machine)`, `(:Resource)-[:HELD_BY]->(:Task)`, `(:Task)-[:CHILD_OF]->(:Task)`.

**Design rules:**

- Anything nondeterministic (LLM calls, Relate writes, clocks, random ids) lives inside an activity, never in workflow code. Replay depends on it.
- The DNF algebra (product, union, minimize, discharge) is plain deterministic code. The LLM only produces a node's first `Suspend(D)` from the situation.
- Graph writes are idempotent (MERGE on stable keys), so an activity retried after a crash never duplicates a wait edge or an order.
- Two sources of truth after a crash, Dapr history and the Relate file, must agree. Relate writes happen only inside activities whose result Dapr records.

### Each tool, shaped by its constraint

Each tool's limitation is used as a design feature rather than worked around.

- **Relate: one writer per process becomes the expediter.** A kitchen has one person at the pass who commits orders. Agents propose world changes; only the Chef de cuisine's activities commit them to the graph. The single-writer limit becomes the world model's consistency guarantee and keeps Dapr history and the graph in agreement after a crash. The bottleneck query over `WAITS_ON` edges is the orchestrator's friction map.
- **Diagrid: activities are at-least-once, and waiting is free.** At-least-once forces idempotent world writes (`MERGE` on stable keys). Free waiting is the economic core of the inversion. Preconditions are checked in the graph first (a Cypher query, zero tokens); the LLM runs only when they pass or the situation is ambiguous. Non-suspendable tasks (the caramel) start only when every precondition holds.
- **CrewAI: declarative tasks and personas, as a kitchen brigade.** Escoffier's brigade de cuisine is the original hierarchical multi-agent org chart. `expected_output` is the postcondition Q, and `output_pydantic = Outcome{done | suspend, class, needs}` makes a precondition failure a typed output. CrewAI's hierarchical manager stays out of sequencing, because replay must be deterministic.
- **Nasiko: minimal, as evidence.** Traces for the multi-agent recovery bonus (one agent waiting while another is interrupted), and one number: tokens re-spent after the crash = 0.
- **NVL (Neo4j Visualization Library): the live picture.** The rendering engine behind Neo4j's own graph tools, so it is native to a sponsor. A small web page renders the kitchen graph: agents colored by state (working, suspended with a class badge, done), condition and resource nodes, people, and `WAITS_ON` edges appearing and clearing. Beside it, Diagrid's console shows the same instance IDs before and after the crash. [NVL docs](https://neo4j.com/docs/api/nvl/current/index.html), [npm](https://npmjs.com/package/%40neo4j-nvl%2Fbase).

### Native model mapping

| Formal model | Implementation |
| --- | --- |
| Agent node | A Dapr workflow instance in our own code (deterministic) |
| Attempt | One CrewAI crew run through Diagrid's runner; every LLM and tool call is a recorded step |
| Precondition check | A Relate query activity before any LLM call |
| Done(Q) / Suspend(D) | The crew's typed `Outcome` output |
| Suspension | `wait_for_external_event` or a durable timer in our workflow, never inside CrewAI |
| World write | An idempotent Relate activity, committed only by the Head Baker |
| Crash | Worker restart with the same app identity; Dapr replays history |

**Open questions for mentors:** (Diagrid) can a `DaprWorkflowAgentRunner` crew run as a child workflow of ours, or must we call it as an activity? (Relate) can a second process read the `.rl` file while the worker writes it? If not, the worker serves a graph snapshot endpoint that the NVL page polls, and during the crash the picture goes dark, then returns identical.

**Framework:** CrewAI is the default, matching the event's stack. Diagrid's LangGraph runner (`DaprWorkflowGraphRunner`) is the fallback if the CrewAI wiring blocks.

## How we hit the judging criteria

The design earns both +2 bonuses by construction: self-suspension is "pause for an external event," and killing the worker while agents are suspended is "one agent waiting while another is interrupted." Scoring is 1 to 5 per category, divided by 5 and multiplied by its weight; ties go to Resilience, then Business value.

| Criterion | Weight | What judges want | How we deliver it | Evidence on screen |
| --- | --- | --- | --- | --- |
| Resilience | 40% | Diagrid workflows; interrupt live after 2+ completed steps; same run resumes from saved state and finishes correctly | Kill the worker after the first choux bake and the pastry cream are done, while Pantry waits on eggs, the Decorator waits on the couple, and the Filler is mid-batch | Same instance IDs before and after; history shows completed steps not re-run; the tower completes |
| Business value | 25% | Named user and problem; quantified cost of a failed run | User: whoever runs agents beside people and shared resources. Each croquembouche failure maps to a business class in the taxonomy table | Tokens re-spent after the crash = 0 (Nasiko); work redone = 0 puffs; unsafe actions = 0 |
| Technical execution | 20% | End-to-end workflow with error handling; multi-agent handoffs surviving the interruption | 10 agents, 8 typed suspend classes, idempotent graph writes, precondition-first start for the non-suspendable caramel, replan on revision | Handoff piper to oven to filler to assembler completes after the crash |
| Presentation and demo | 10% | Who it helps, what success looks like, clear and on time | Thesis line, then a scripted 3-minute run with each class narrated as naive move vs graceful quit | Live NVL graph as the main visual |
| Documentation | 5% | Repo shared; run steps, recovery test, stored state, known limits; short video | README with prerequisites, sample order, kill and restart commands, how to find the same instance ID, known limits | Video with run ID, completed steps before, outcome after |
| Bonus: pause and resume | +2 | Pause for approval or an external event; resume the same run | Every suspend is `wait_for_external_event` or a timer; egg delivery, the couple's answer and the gold-leaf approval resume the same instances | Event raised from the CLI, instance continues |
| Bonus: multi-agent recovery | +2 | Nasiko shows one agent waiting while another is interrupted; handoff completes after recovery | The crash lands while three agents are suspended and one is mid-step | Nasiko trace across the crash; handoff completes |
| Bonus: public repo | +1 | Public repo with run instructions | Public GitHub repo | Link in submission |

**Why it should win the Resilience tiebreak:** most entries will show one crash and one resume. Ours shows that a crash landing *on top of* deliberate suspensions changes nothing: every suspended agent is still suspended, still waiting on the same thing, and still wakes correctly.

## Demo script (about 3 minutes)

1. **Hook (20s):** "The theme is agents that won't quit. Ours know when to quit. Once you can safely recover an agent, you can safely stop one."
2. **The order (15s):** a wedding croquembouche for 80. The Chef fans out 10 agents; the NVL graph lights up.
3. **Calm physics (30s):** the Filler suspends on cooling and chill timers (dependency); the Decorator waits for the oven instead of opening the door on the choux (contention). The first bake and the cream complete.
4. **People enter (30s):** eggs run out and Pantry suspends on a delivery (depletion); "no nuts?" sends the Decorator to wait on the couple (ambiguity). The graph shows who waits on whom.
5. **The crash (20s):** kill the worker while three agents are suspended and the Filler is mid-batch. The graph goes dark.
6. **Recovery (25s):** restart. The graph returns identical; same instance IDs in Diagrid's console; waiting agents still waiting; no puff piped twice.
7. **The world moves (25s):** eggs arrive, the couple answers, the gold leaf is approved (authority), and exactly those agents wake. The guest count jumps to 120 and the Chef replans, keeping finished puffs (revision).
8. **The finale (25s):** the thermometer is stuck, so the Caramelier never starts (fault). A replacement arrives, the caramel goes on, and the tower is glued in one unbroken pass. Close on the numbers: 8 classes, 1 mechanism, 0 work lost.

Backup for the live demo: recorded video, plus a screenshot of the run history, as the builder guide asks.

## Scope, timeline and risks

Submission closes at 4:30 PM; live demos start at 5:30 PM. Build to the minimum below first, then add stretch items only once a full recorded run exists.

**Minimum:** 10 agents as Dapr workflows; all 8 suspend classes triggered by a scripted run and a CLI of simulated people; one crash; the NVL graph page; Nasiko traces for the bonus.

**Stretch:** DNF propagation and min-cost asks; naive baseline agent for side-by-side cost; humidity as an ambient condition; deadlock detection query shown live.

| Time | Milestone |
| --- | --- |
| 12:15 PM | Formulation locked; starter repo running with `diagrid whoami` |
| 1:30 PM | One parent and two child workflows; suspend on event and resume works |
| 2:30 PM | All 10 agents and 8 suspend classes; Relate wake query; crash and restart rehearsed |
| 3:15 PM | NVL graph page live; Nasiko traces |
| 3:30 PM | Feature freeze; README |
| 4:15 PM | Demo video recorded |
| 4:30 PM | Submitted and confirmed "Entered for judging" |

**Risks:**

- Relate allows one writer per process: keep all graph writes in the single worker, inside activities.
- Nondeterminism leaking into workflow code breaks replay: review every workflow function against the design rules.
- Nasiko setup may eat time: if blocked by 3:00 PM, fall back to Dapr history plus our own token ledger, and say so.
- Live demo timing: compress the chill and cool timers to seconds.

**Open questions:**

- Can a CrewAI crew run as a child workflow under Diagrid's runner, or only as an activity?
- Can the NVL page read Relate directly while the worker writes, or does it poll a snapshot endpoint?
- Do all 10 agents need an LLM, or only the ones that face ambiguity and replanning (Chef, Decorator, Front of house), with the rest deterministic to save model calls?
