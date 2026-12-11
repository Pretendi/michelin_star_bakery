# Running it: the kitchen, the live graph, the 8-class reel, and the demo

Everything runs locally against Diagrid Cloud. Nasiko deployment is separate and not covered here yet.

## One-time setup (already done on this machine)

```bash
uv sync                                   # Python 3.12 env with the pinned deps
scripts/build_nvl.sh                      # builds web/vendor/nvl.mjs (NVL is never committed)
uv run playwright install chromium        # only for automated screenshots
```

`.env` needs `OPENAI_API_KEY` plus the four `DAPR_*` values (`uv run diagrid-env michelin-brigade-dev` writes those).
Check what's set without printing secrets: `grep -c '^DAPR_API_TOKEN=.' .env`.

## The three terminals

| Terminal | Command | What it is |
| --- | --- | --- |
| 1. Kitchen | `scripts/supervise.sh` | The worker (all 10 agents + the world graph), **restarted automatically** when it dies, as Nasiko would. Use `uv run worker` instead if you want to restart it by hand on camera. |
| 2. Page | `uv run kitchen ui` | Serves http://localhost:8080 (the live graph) and http://localhost:8080/classes.html (the reel). Separate process, so the pages stay up during a crash. |
| 3. World | `uv run kitchen …` or `scripts/demo.sh` | You, the couple, the suppliers, chaos |

The worker takes **about 20–30 s to start** (Python + CrewAI imports). Wait for `kitchen open: waiting for orders` before ordering.
`order`, `reset` and every event need the worker connected: Diagrid refuses them otherwise.

## The live graph: http://localhost:8080

- **Node colours:** amber is working, bright yellow is thinking (asking its LLM), blue is suspended (label shows `⏸ class`), purple is waking, green is done.
- **Waits:** blue "waits on" edges point from a suspended agent to the false condition it needs. Red pills are false conditions, green pills true ones. Pink nodes are people, grey are machines (timer, runtime), orange is the oven.
- **Sidebar:** each station's state and note (the LLM's own words when it blocked), which of the 8 classes have happened so far, and batch counts.
- **Crash:** the header pill turns red, **"kitchen down"**, and a banner says `process_alive = false`. The picture stays (it's the last snapshot). On restart it continues.

## The 8-class reel: http://localhost:8080/classes.html

- Plays the 8 classes automatically (about 9 s each), then a summary matrix.
- **Keys:** `→` / `←` scene, `G` cycles **Kitchen → Business → General**, `Space` pause/play.
- **URL options:** `?scene=5` (1–8, 9 is the summary), `?domain=general|business|kitchen`, `?auto=0` (static, all four beats shown), `?beat=1200` (ms per beat).
- Kitchen scenes quote the real LLM note from the latest run, if there is one in `web/graph.json`. Run the demo once before recording the reel, so the quotes are there.

## The demo run

### Scripted, one keypress per step (for recording)

```bash
scripts/demo.sh            # press Enter to fire each step; the prompt says what's about to happen
```

Steps: order for 80 → (watch the stops) → eggs → **crash** → restart → the couple answers → chef approves the gold leaf → guests become 120 → thermometer arrives → done.

- With `scripts/supervise.sh` in terminal 1, the restart is automatic. Just wait about 30 s at the restart step.
- With plain `uv run worker`, run it again yourself in terminal 1 at that step.

### Hands-free (rehearsal, background run)

```bash
AUTO=1 RESTART_WAIT=30 scripts/demo.sh     # needs scripts/supervise.sh in terminal 1
```

The whole run takes about 5 minutes.

### By hand, any order

```bash
uv run kitchen order "Wedding croquembouche for 80"   # also terminates any earlier running order
uv run kitchen status                                 # each agent's state, class and note
uv run kitchen eggs
uv run kitchen couple "It's a severe nut allergy, nothing with nuts at all please"
uv run kitchen approve
uv run kitchen guests 120
uv run kitchen thermometer
uv run kitchen kill                                   # kill -9 the worker from outside (supervise.sh restarts it)
uv run kitchen kill working filler                    # …once the filler is mid-batch (also: thinking, suspended)
uv run kitchen proof [--diff]                         # completed steps per workflow, from Diagrid's history
uv run kitchen verify                                 # ✓/✗: did the order finish correctly?
uv run kitchen crash                                  # backup: the worker kills itself on request
uv run kitchen reset                                  # terminate running orders (worker must be up)
```

### What you should see, in order

1. **Right after the order** (the first ~30 s):
   - **Piper:** its agent plans 4 batches and pipes them.
   - **Oven:** waits (dependency), then bakes.
   - **Decorator:** waits on the oven (**contention**), then its LLM blocks on the "no nuts" question (**ambiguity**).
   - **Pantry:** its LLM blocks on the $200 gold leaf (**authority**).
   - **Crème station:** waits on eggs (**depletion**).
   - **Caramelier:** waits on the thermometer and retries every 5 s (**fault**).
   - **Filler and assembler:** wait on upstream work (**dependency**).
2. **eggs:** the crème station wakes and cooks, then the filler waits on two durable timers (**dependency on time**).
3. **crash:** the page shows "kitchen down". After the restart it's the same run ID, and every waiting agent is still waiting on the same thing (**host failure**).
4. **couple:** Front of house turns the reply into a nut policy, and the decorator wakes and makes a nut-free base.
5. **approve:** the Pantry wakes and buys the gold leaf, once.
6. **guests 120 (revision):** the piper, oven and filler re-run for **batches 5–6 only**. The caramel never started, so nothing is wasted.
7. **thermometer:** the caramel runs in one pass, then the assembler builds the tower, then the chef finishes.

## Proof for the video (Diagrid)

```bash
diagrid workflow list --id michelin-brigade-dev                    # every run and station, with status
diagrid workflow list --id michelin-brigade-dev --status running   # during the crash: still RUNNING with no process
diagrid workflow get <run-id> --id michelin-brigade-dev            # the order's output: per-agent turns, suspensions, step runs
diagrid workflow get <run-id>-pantry-turn1 --id michelin-brigade-dev | grep -o 'report_blocked[^{]*{[^}]*}' | grep args | head -1   # the LLM's own stop, as a recorded tool call
```

In the Diagrid Console (catalyst.diagrid.io), go to **Monitor → Workflows** and open the run. Every workflow's **custom status** says what it's doing or waiting on, e.g. `⏸ authority: waiting on gold_leaf_approved`. From the terminal:

```bash
diagrid workflow list --id michelin-brigade-dev --status running -o json | python3 -c "import json,sys; [print(w['workflowId'], '|', w.get('customStatus','')) for w in json.load(sys.stdin)]"
```

All 10 agents are also in Diagrid's agent registry (`michelin-brigade`, `michelin-brigade-oven`, …). It has the same instance ID before and after the crash, and the child workflows are listed per station (`<run>-oven`, `<run>-decorator-turn1`, …).

The order's final output also has the numbers. The batch stations' "step runs" equal their batch count (6 each), so **no batch was made twice, across the crash**.

## Suggested video flow (about 3 minutes)

1. **The reel, General mode** (`classes.html?domain=general`): 8 scenes in about 70 s at `?beat=1200`, or step through with `→`. Then the summary matrix.
2. **The live graph** with `scripts/demo.sh` in a terminal beside it: order, stops, eggs, **crash**, restart, couple, approve, 120 guests, thermometer.
3. **Diagrid Console:** the same run ID, completed, with the step history.
4. **Back to the reel's summary:** "8 classes · 1 mechanism · 0 work lost", with the live run's numbers.

## Tunables (`.env` or the shell)

| Variable | Default | Effect |
| --- | --- | --- |
| `STEP_SECONDS` | 1.5 | Duration of each step (batch, cook, …) |
| `COOL_SECONDS`, `CHILL_SECONDS` | 6, 10 | The filler's durable timers |
| `FAULT_RETRY_SECONDS` | 5 | How often the caramelier re-checks the thermometer |
| `MODEL`, `REASONING_EFFORT` | `openai/gpt-6.1-terra`, `low` | The LLM for every agent |

## If something looks wrong

| Symptom | Fix |
| --- | --- |
| `no workflow worker is connected` (also for events sent during a restart) | Start the worker (terminal 1) and wait for `kitchen open` |
| Agents from an old run act in a new one | `uv run kitchen reset` with the worker up (`order` does this automatically) |
| `No kitchen graph yet` | Start the worker and place an order first |
| Port 8080 in use | `uv run kitchen ui 8081` |
| Graph page blank | `ls web/vendor/nvl.mjs`; if it's missing, run `scripts/build_nvl.sh` |
| Two workers at once | `pkill -f bin/worker`, and `pkill -f supervise.sh` if you used it. Only one process may own the graph file |
| A station stuck "thinking" | Check terminal 1 for an LLM error. The house rule takes over when an LLM call fails |
