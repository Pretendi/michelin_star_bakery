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

1. `uv run kitchen order "Wedding croquembouche for 80"` places an order. Wait for the stops, then `uv run kitchen eggs`.
2. `uv run kitchen crash` kills the worker process mid-run, while six agents are suspended and one is mid-timer.
3. Restart the worker (`scripts/supervise.sh` does it for you). It's the same run ID: every suspended agent is still waiting on the same thing, and the timer fires.
4. Finish with `couple`, `approve`, `guests 120` and `thermometer`. The order's output in Diagrid lists each agent's turns, suspensions and step runs. The batch stations run exactly 6 batch steps for 6 batches.

To find the same run before and after the crash:
- **Terminal:** `diagrid workflow list --id michelin-brigade-dev` shows every run with its status.
- **Console:** Diagrid Console → Monitor → Workflows shows each workflow's custom status, e.g. `⏸ authority: waiting on gold_leaf_approved`.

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

Built on the Diagrid / Nasiko / Relate hackathon starter.

## Known limits

- **One order at a time** in the kitchen graph. `kitchen order` terminates any earlier run, and a stale-run guard refuses writes from old runs.
- **Restart time:** a restart takes about 25–30 s (Python and CrewAI imports) before work resumes.
- **The DNF algebra is only partly live.** Propagating needs to the root and the cheapest ask aren't wired in.
- **LLM failures fall back to house rules,** labelled "(house rule)" wherever they show.
- **Nasiko:** after a crash, LLM calls need a live chat flow. If the platform's recovery window passes, stations fall back to house rules.
- More in [docs/gaps.md](docs/gaps.md).
