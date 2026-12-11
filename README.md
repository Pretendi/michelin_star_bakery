# Agents that know when to quit

**Durable Agents Hack Day · 2026-12-11 · michelin_star_bakery**

The hackathon asks for agents that won't quit. We built agents that **know when to quit**. When an agent lacks what it needs, it suspends itself on purpose and says exactly what would unblock it, instead of spinning, retrying blindly or taking a drastic action. A process crash is treated as the same thing: a suspension whose waker is the runtime.

> *Durable execution doesn't just let agents survive interruptions. It lets them choose them.*

**8 classes of interruption · 1 mechanism · 0 work lost.**

## What it does

A 10-agent CrewAI pastry brigade builds a wedding croquembouche on **Diagrid** durable workflows, with a **Relate** world graph and a **Nasiko** deployment. Every precondition class shows up in one run:

| Class | Question | In the kitchen | Waker |
| --- | --- | --- | --- |
| Contention | Is it free? | The Decorator waits for the oven instead of opening the door on the choux | Release event |
| Depletion | Is there any? | The crème station waits for the egg delivery | Replenish event |
| Fault | Does it work? | The Caramelier never starts with a stuck thermometer; it re-checks on a timer | Timer, or repair event |
| Ambiguity | Do I know? | The Decorator's LLM stops on "no nuts" against an almond base and asks the couple | Answer event |
| Authority | May I? | The Pantry's LLM stops on $200 of gold leaf against a $60 budget | Approval event |
| Dependency | Is it time? | The Filler waits on durable cooling and chilling timers | Completion event, or timer |
| Revision | Is it still wanted? | 80 guests become 120: only the missing batches are made | Change event, then replan |
| Host failure | Am I alive? | The kitchen process is killed mid-run; the same run resumes from history | Restart and replay |

## Screenshots

**The live kitchen graph.** This is run `bake-c17442fe`, finished after 3 `kill -9`s, with every station done and the order revised to 120 guests. Each station's note is its agent's own words, and "(house rule)" marks a fallback.

![Live kitchen graph](docs/screenshots/live_graph.png)

**The 8-class reel** (`web/classes.html`). Each class gets its general name, then the situation, the naive agent's move, our quit, and the waker. Kitchen scenes quote the live run.

| Authority, kitchen (with the Pantry's real quote) | Authority, business |
| --- | --- |
| ![Authority, kitchen](docs/screenshots/reel_authority_kitchen.png) | ![Authority, business](docs/screenshots/reel_authority_business.png) |

| Fault, general form | Summary: 8 classes · 1 mechanism · 0 work lost |
| --- | --- |
| ![Fault, general](docs/screenshots/reel_fault_general.png) | ![Summary](docs/screenshots/reel_summary.png) |

## How it works (short)

- **Each agent is a durable workflow.** It checks its preconditions in the Relate graph (zero tokens). Only when acting is possible does it run its CrewAI agent, as a Diagrid durable agent workflow.
- **Stopping is a typed result.** An agent ends its turn by calling `report_done` or `report_blocked(class, needs, note)`; those are its only tools, so it can't take drastic actions. The block is validated:
  - it must be one of the 8 classes and name known conditions;
  - it must not wait on something already true (anti-spin);
  - it must not wait on what the agent controls itself (discharge).
- **What it needs** is a DNF over conditions, written to the graph as `WAITS_ON` edges. One Cypher query wakes exactly the agents whose needs became true. A wake means "check again", so duplicate events are harmless.
- **A crash is the same wait.** A suspended agent holds no process: it's a pending event or timer in Diagrid's history. Graph writes are idempotent (`MERGE` on stable keys), so a retried step never makes a batch twice.

The full explanation is in [docs/how_it_works.md](docs/how_it_works.md).

## Run it

Prerequisites: Python 3.12, [uv](https://docs.astral.sh/uv/), Node (for the graph page's NVL bundle), a Diagrid Cloud account, and an OpenAI key.

```bash
uv sync
scripts/build_nvl.sh                                   # local NVL bundle (NVL is proprietary, never committed)
cp .env.example .env                                   # add OPENAI_API_KEY
diagrid login
diagrid agent create michelin-brigade-dev --project default --wait
uv run diagrid-env michelin-brigade-dev                # the four DAPR_* values into .env

scripts/supervise.sh                                   # terminal 1: the kitchen (restarts itself if killed)
uv run kitchen ui                                      # terminal 2: http://localhost:8080 and /classes.html
scripts/demo.sh                                        # terminal 3: the scenario, one Enter per step
```

The full runbook, including the 8-class reel and the proof commands, is in [docs/running.md](docs/running.md).

## The recovery test

`CHAOS=1 AUTO=1 scripts/demo.sh` plays the whole scenario and kills the worker with an outside `kill -9` three times: mid-LLM-call, mid-batch, and while everything waits. Then `uv run kitchen verify` checks that it finished **correctly**:
- the same run is `COMPLETED` in Diagrid;
- batches 1..n exist exactly once for the final guest count;
- 0 completed steps were redone;
- the gold leaf was bought once, after approval;
- the base was made after the nut policy was known;
- the non-suspendable caramel started once, after all its preconditions.

**Latest: run `bake-c17442fe`, 3 kills, PASS.** The log and checks are in [docs/recovery_test.md](docs/recovery_test.md).

By hand:
- `uv run kitchen proof` shows completed steps per workflow, read from **Diagrid's history**.
- `uv run kitchen kill working filler` kills the worker mid-batch; `scripts/supervise.sh` restarts it.
- `uv run kitchen proof --diff` checks that every earlier completed activity is still completed in the same run.
- `uv run kitchen verify` runs the final checks.

To find the same run before and after a crash:
- **Terminal:** `diagrid workflow list --id michelin-brigade-dev`.
- **Console:** Diagrid Console → Monitor → Workflows shows each workflow's custom status, e.g. `⏸ authority: waiting on gold_leaf_approved`.

## Bonus: pause and resume

The run **pauses for human approval and resumes the same run when it arrives.**
- **The pause:** the Pantry's agent stops on $200 of gold leaf against a $60 budget (`report_blocked`, class *authority*). Its workflow waits on an external event, holding no process and spending no tokens. Diagrid shows the custom status `⏸ authority: waiting on gold_leaf_approved`.
- **The resume:** `uv run kitchen approve` raises the event. The same instance (`<run>-pantry`) wakes, buys the gold leaf once, and the order carries on.

The couple's answer (ambiguity), the egg delivery (depletion) and the new thermometer (fault) work the same way.

## Diagrid features used

| Feature | Where |
| --- | --- |
| Workflows, and child workflows | `chef_workflow` starts one `station_workflow` per station; each CrewAI turn is a child (`bakery/kitchen.py`) |
| The CrewAI durable agent runner | Every LLM call and tool call is a durable step (`diagrid.agent.crewai`; `Runner` in `bakery/durable.py`) |
| External events | `wake` per station, and `world` for the chef (`_suspend`, `chef_workflow`) |
| Durable timers | Cooling and chilling (`when_all(create_timer(...))` in `_suspend`) |
| Waits with a timeout | Fault retry: `wait_for_external_event("wake", timeout=...)` |
| Retry policies | `RETRY` on every activity that touches the world |
| Custom status | Every workflow, e.g. `⏸ authority: waiting on gold_leaf_approved` |
| Replay after a kill | The recovery test: [docs/recovery_test.md](docs/recovery_test.md) |
| Workflow history | `kitchen proof` reads completed steps from it (`bakery/kitchen_cli.py`) |
| Agent registry | All 10 CrewAI agents (`Runner.register_brigade`) |
| State store | On Nasiko, the world graph is saved to `kvstore` and restored on start-up (`bakery/world.py`) |

## Where state lives

| State | Where |
| --- | --- |
| Workflow progress, waits, timers, LLM and tool calls | Diagrid workflow history |
| The world (conditions, who waits on what, batches, suspension log) | Relate: `data/kitchen.rl` locally. On Nasiko, `/dev/shm`, saved to Diagrid's `kvstore` after every change and restored on start-up |
| What the pages show | `web/graph.json`, a snapshot exported after every change |

## Stack

- **Diagrid:** workflows, child workflows, external events, durable timers, and replay. The CrewAI agent loop runs as Diagrid's durable agent workflow. All 10 agents are in the agent registry.
- **CrewAI:** 10 `crewai.Agent` personas. Each ends its turn with a typed tool call.
- **Relate:** the embedded world graph, with Cypher wake, `MERGE` idempotency and derived conditions.
- **Nasiko:** A2A deployment. One chat message is one order.
- **NVL:** the live graph page.

Built on the Diagrid / Nasiko / Relate hackathon starter. MIT licensed (see `LICENSE`); NVL is proprietary, so it's built locally by `scripts/build_nvl.sh` and never committed.

## Tests

`uv run pytest` runs 35 tests: the starter's, plus our own in `tests/test_kitchen.py`. Ours cover:
- the DNF algebra;
- verdict validation (unknown class, unknown condition, anti-spin, discharge, and LLM failure falling back to the house rule);
- the world graph offline: the wake query wakes exactly the waiting station, no wake-up is lost, a step done twice makes one batch, and stale runs are refused.

## Known limits

- **One order at a time** in the kitchen graph. `kitchen order` terminates any earlier run, and a stale-run guard refuses writes from old runs.
- **Restart time:** a restart takes about 25–30 s (Python and CrewAI imports) before work resumes.
- **The DNF algebra is only partly live.** Propagating needs to the root and the cheapest ask aren't wired in.
- **World events need the worker up.** Diagrid refuses events while no worker is connected, so send them after a restart.
- **LLM failures fall back to house rules,** labelled "(house rule)" wherever they show.
- **Nasiko:** after a crash, LLM calls need a live chat flow. If the platform's recovery window passes, stations fall back to house rules.
- More in [docs/gaps.md](docs/gaps.md).
