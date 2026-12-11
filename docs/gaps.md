# Gaps and remaining to-dos

Status at 14:25 on 2026-12-11.

The full local loop works on Diagrid: all 8 classes and a crash, completed, with no batch made twice. There are 6 commits on `main`, and the 21 starter tests pass; none of our own code has tests yet.

## Diagrid (workflows)

**Used well**
- One loop shared by every station.
- Child workflows: the stations, and each CrewAI turn as Diagrid's own agent workflow.
- External events (wake, world), durable timers, and timeout waits for faults.
- Retry policies, and replay after a real kill, with a guard so the replayed crash request doesn't kill the new process.
- The proof sits in Diagrid's history: the LLM's `report_blocked` is a recorded step.

**Gaps**
- [x] **Fixed: custom status on every workflow.** Was: no custom status. Diagrid's console shows every station as just "RUNNING". A custom status (`⏸ authority: gold_leaf_approved`) would make the suspensions visible in the console itself.
- [x] **Fixed: all 10 agents are in Diagrid's agent registry** (`michelin-brigade`, `michelin-brigade-oven`, …), registered in the background after start-up so restarts stay fast. Was: only one agent registered. Diagrid's agent registry shows one agent (the chef persona), not the brigade.
- [x] **Fixed: a stale-run guard.** Checks and world events from a run other than the current order are refused, and that run ends itself. Was: one order at a time, Old runs are cleaned up by `kitchen reset`, but nothing in the code stops an old run from writing into the current order's graph.

## CrewAI

**Used well**
- The two closing tools with `result_as_answer`, giving typed stops recorded as tool calls.
- The agents have no tools that act on the world.
- Real LLM decisions: the authority and ambiguity stops, and the nut-free base.

**Gaps**
- [x] **Fixed: all 10 agents are real `crewai.Agent` objects** (`crew.AGENTS`), and each turn's Diagrid config is built from them. Was: the 9 stations weren't CrewAI `Agent` objects. Their serialized agent config is built directly for Diagrid's runner; only the chef is a real `crewai.Agent`. Fixing it makes "10 CrewAI agents" literally true.
- [ ] **The chef's LLM turns are thrown away.** Its plan and replan text never reaches the page, and it shows "0 agent turns" in the stats.

## Relate (the world graph)

**Used well**
- An embedded, writable `.rl` file, owned by one writer thread.
- Idempotent `MERGE` keys, and the wake query in Cypher.
- Conditions derived from batch counts, which is what makes the revision work.
- The logged suspensions, and a snapshot for the page.

**Gaps**
- [ ] **Bottleneck and deadlock queries are missing.** The design doc and the pitch promise "which person blocks the most agents" and "cycles in who-waits-for-whom". The oven waiting on itself was exactly such a cycle.
- [ ] **No persistence on Nasiko.** The graph would only live in memory-backed `/dev/shm`, so it wouldn't survive a container restart.

## Nasiko

- [ ] **Not deployed.** The starter's A2A server is wired so that a chat message places an order, but it has never run.
- [ ] **Effect on scoring:** without a deploy there are no Nasiko traces, so no multi-agent recovery bonus (+2) and no Nasiko cost numbers for business value.
- [ ] **Open risks:**
  - Nasiko's router only accepts LLM calls while the originating chat request is open.
  - The graph can only live in `/dev/shm`.
  - It's unclear whether the graph page can be reached on Nasiko.
  - Sending events from the laptop to a different Diagrid identity is untested.
  - A full run takes about 5 minutes, which equals the 300 s chat-turn timeout.
- [ ] **`AgentCard.json` still describes the Orbital Pizza agent.**

## NVL (the graph page) and the reel

- [ ] **Labels on the live graph are small** at full-graph zoom.
- [ ] **NVL's license** only allows use with Neo4j Aura or Neo4j's commercial database products. We build it locally and never commit it; whether using it with Relate is allowed is a question for the Neo4j mentors.

## Formal model

- [x] Discharge on LLM stops, and validated blocks (unknown conditions and already-true needs are rejected).
- [ ] **Propagation and cheapest ask:** combining every station's blockers up to the chef, and computing the cheapest human ask from that. The code exists in `bakery/dnf.py` but isn't wired in.
- [ ] **Naive-agent baseline:** a side-by-side cost comparison doesn't exist (a design-doc stretch goal).

## Evidence and docs

- [ ] **No token ledger.** "0 tokens while blocked" is true by construction, but there's no number to show for it.
- [ ] **No README.**
- [ ] **`docs/how_it_works.md` is slightly out of date:** it still lists fault-retry counting and discharge as gaps, though both are now fixed.
- [ ] **No tests for our code** (`dnf`, `world`).

---

## Remaining to-dos

Effort is wall-clock time. Impact is tied to the rubric weights.

| # | Item | Effort | Impact | Risk |
| --- | --- | --- | --- | --- |
| **Must do before submitting** | | | | |
| 1 | **README** (pitch, architecture, run steps, the kill and restart test, where state lives, known limits, links to the docs), plus screenshots in `docs/screenshots/` | 20 min | Docs 5%; the submission requires it | none |
| 2 | **Demo video** (Paul records it; screens and URLs prepared) | 25 min | Presentation 10%; required | low |
| 3 | **Public repo check, and the submission itself** | 5 min | +1 bonus | none |
| **Cheap, high-value elegance** | | | | |
| 4 | **Custom status on workflows**, so Diagrid's console shows each station's class and condition | 10 min | Resilience 40%: the "same run, still waiting on X" proof becomes visible in the console | low |
| 5 | **Token ledger:** count LLM tokens per station and per state; show "tokens while blocked: 0 · tokens re-spent after the crash: 0" on the page and in the final output | 20 min | Business value 25%: turns a claim into a number | low |
| 6 | **Bottleneck and deadlock queries** in Cypher, shown in the sidebar | 15 min | Technical 20%, and keeps a design-doc promise | low |
| 7 | **Make all 10 agents real `crewai.Agent` objects**, and show the chef's plan and replan text | 15 min | Honesty of the "10 CrewAI agents" claim | low to medium |
| 8 | **Guard against stale runs:** activities ignore any run other than the current order | 10 min | Robustness on stage | low |
| **Larger items** | | | | |
| 9 | **Nasiko deploy:** writable path, graph persistence via Diagrid's state store, `kitchen --run`, AgentCard, LLM config, secrets, upload, test a crash on Nasiko | 45–60 min | +2 bonus (multi-agent recovery traces), and Nasiko's cost view | **high** |
| 10 | **Propagation and cheapest ask:** combine all blockers at the chef, remove what the chef can grant, show the cheapest thing a person can do to unblock the tower | 30 min | The thesis line made literal | medium |
| 11 | **Naive-agent baseline:** a mode that retries instead of stopping, for a side-by-side token count | 40 min | Business value: the before/after story | medium |
| **Polish** | | | | |
| 12 | Bigger labels on the live graph (or zoom in on the stations) | 10 min | Presentation | low |
| 13 | Update `docs/how_it_works.md` | 10 min | Docs | none |
| 14 | Tests for `dnf` and a dry run of the world scenario | 15 min | Technical rigour | none |
| 15 | Rewrite `AgentCard.json` for the brigade (needed for Nasiko) | 5 min | — | none |

## Suggested freeze line

- **Feature freeze at 15:15.** That leaves 45 minutes for the README, video and submission.
- **Do, in this order:** 4 → 5 → 6 → 8 → 12, plus 1, 13 and 14 alongside.
- **Nasiko (9):** only if the remaining time goes to that bonus instead of polish. It's high-variance and could take the whole window.
- **Optional:** 7 and 10.
- **Doesn't fit:** 11.
