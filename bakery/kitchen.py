"""The kitchen's durable workflows: the chef, and one loop for every station.

    station_workflow:  check (graph, 0 tokens) -> suspend and wait, or
                       ask the agent (child workflow) -> suspend and wait, or
                       do the steps (one activity each) -> done

A suspension is a wait in this workflow, never inside CrewAI: an external
'wake' event (raised when a condition the station waits on becomes true), a
durable timer (cooling, chilling), or a wake with a timeout (fault: retry).
Waiting holds no process and spends no tokens. A crash is the same wait with
the runtime as the waker: on restart Dapr replays the history, finished steps
come back from storage, and suspended stations are still waiting on the same thing.

Workflow functions are deterministic: everything that touches the graph, the
clock or the network is an activity.
"""

import logging
import os
import re
import time
from datetime import timedelta
from typing import Any

from dapr.ext.workflow import DaprWorkflowClient, DaprWorkflowContext, RetryPolicy, WorkflowActivityContext, when_all

from . import crew, world
from .brigade import FAULT_RETRY_SECONDS, STATIONS, STEP_SECONDS

log = logging.getLogger("bakery.kitchen")

AGENT_WORKFLOW = ""  # Diagrid's CrewAI agent workflow name, set by register()
PROCESS_STARTED = time.time()
RETRY = RetryPolicy(max_number_of_attempts=3, first_retry_interval=timedelta(seconds=1), backoff_coefficient=2.0,
                    max_retry_interval=timedelta(seconds=10))


# ---------------------------------------------------------------- workflows


def chef_workflow(ctx: DaprWorkflowContext, inp: dict[str, Any]):
    run = ctx.instance_id
    ctx.set_custom_status("seeding the kitchen")
    order = yield ctx.call_activity(seed_world, input={"run": run, "order": inp.get("order", "")})
    ctx.set_custom_status(f"planning {order['guests']} guests")
    yield from _chef_turn(ctx, run, "plan", order)
    for sid in STATIONS:
        ctx.call_child_workflow(station_workflow, input={"station": sid, "chef": run}, instance_id=f"{run}-{sid}")
    rounds: dict[str, int] = {}
    while True:
        ctx.set_custom_status(f"expediting {len(STATIONS)} stations; waiting on the world")
        ev = yield ctx.wait_for_external_event("world")
        res = yield ctx.call_activity(apply_world_event, input={"run": run, "event": ev}, retry_policy=RETRY)
        if res.get("stale"):
            ctx.set_custom_status("stale run: superseded by a newer order")
            return {"final_response": "Superseded by a newer order.", "messages": [], "iterations": 0, "status": "completed"}
        for sid in res["rerun"]:
            rounds[sid] = rounds.get(sid, 1) + 1
            ctx.call_child_workflow(station_workflow, input={"station": sid, "chef": run},
                                    instance_id=f"{run}-{sid}-r{rounds[sid]}")
        if res["narrate"]:
            ctx.set_custom_status(f"revision: replanning to {res['order'].get('target')} puffs")
            yield from _chef_turn(ctx, run, f"replan-v{res['version']}", {**res["order"], "note": res["narrate"]})
        if res["finished"]:
            break
    ctx.set_custom_status("✓ tower complete")
    return (yield ctx.call_activity(final_report, input={"run": run}))


def _chef_turn(ctx: DaprWorkflowContext, run: str, label: str, situation: dict[str, Any]):
    """The chef's own CrewAI turn: it states the plan (or the replan). The plan itself is deterministic."""
    yield ctx.call_activity(note_llm_turn, input={"station": "chef"})
    output, error = None, None
    try:
        output = yield ctx.call_child_workflow(AGENT_WORKFLOW, input=crew.agent_input("chef", {"note": "", **situation}, run),
                                               instance_id=f"{run}-chef-{label}")
    except Exception as e:
        error = str(e)
    yield ctx.call_activity(record_chef_plan, input={"output": output, "error": error})


def station_workflow(ctx: DaprWorkflowContext, inp: dict[str, Any]):
    sid, chef = inp["station"], inp["chef"]
    turn = 0
    while True:
        ctx.set_custom_status("checking preconditions")
        check = yield ctx.call_activity(check_preconditions, input={"station": sid, "run": chef}, retry_policy=RETRY)
        if check.get("stale"):
            ctx.set_custom_status("stale run: superseded by a newer order")
            return {"station": sid, "stale": True}
        if check["unmet"]:
            yield from _suspend(ctx, sid, check["cls"], check["needs"], check["note"], check["timers"])
            continue
        turn += 1
        ctx.set_custom_status(f"asking its agent (turn {turn})")
        output, error = None, None
        yield ctx.call_activity(note_llm_turn, input={"station": sid})
        try:
            output = yield ctx.call_child_workflow(AGENT_WORKFLOW, input=crew.agent_input(sid, check["situation"], ctx.instance_id),
                                                   instance_id=f"{ctx.instance_id}-turn{turn}")
        except Exception as e:
            error = str(e)
        v = yield ctx.call_activity(read_verdict, input={"station": sid, "output": output, "error": error})
        if v["kind"] == "blocked":
            yield from _suspend(ctx, sid, v["cls"], v["needs"], v["note"], {})
            continue
        steps = yield ctx.call_activity(plan_steps, input={"station": sid})
        for step in steps:
            ctx.set_custom_status(f"working: {step}")
            yield ctx.call_activity(do_step, input={"station": sid, "step": step}, retry_policy=RETRY)
        yield ctx.call_activity(record_done, input={"station": sid, "chef": chef, "summary": v.get("summary", "")},
                                retry_policy=RETRY)
        ctx.set_custom_status(f"✓ done: {v.get('summary', '')}"[:200])
        return {"station": sid, "turns": turn, "steps": steps}


def _suspend(ctx: DaprWorkflowContext, sid: str, cls: str, needs: list[list[str]], note: str, timers: dict[str, int]):
    wait = " or ".join(" + ".join(t) for t in needs)
    ctx.set_custom_status(f"⏸ {cls}: waiting on {wait}"[:200])
    r = yield ctx.call_activity(record_suspension, input={"station": sid, "cls": cls, "needs": needs, "note": note},
                                retry_policy=RETRY)
    if r["satisfied"]:
        return
    if timers:  # dependency on elapsed time: durable timers, then this station sets the conditions itself
        yield when_all([ctx.create_timer(timedelta(seconds=s)) for s in timers.values()])
        yield ctx.call_activity(timers_elapsed, input={"station": sid, "names": list(timers)})
    elif cls == "fault":  # transient? retry on a timer, or wake early on a repair
        try:
            yield ctx.wait_for_external_event("wake", timeout=timedelta(seconds=FAULT_RETRY_SECONDS))
        except TimeoutError:
            pass
    else:
        yield ctx.wait_for_external_event("wake")


# ---------------------------------------------------------------- activities


def seed_world(ctx: WorkflowActivityContext, inp: dict[str, Any]) -> dict[str, Any]:
    m = re.search(r"(\d+)\s*(guests|people|pax)?", inp["order"])
    guests = int(m[1]) if m else 80
    return world.seed(inp["run"], inp["order"] or f"Wedding croquembouche for {guests}", guests)


def check_preconditions(ctx: WorkflowActivityContext, inp: dict[str, Any]) -> dict[str, Any]:
    return world.check(inp["station"], ctx.workflow_id, inp.get("run", ""))


def note_llm_turn(ctx: WorkflowActivityContext, inp: dict[str, Any]) -> None:
    world.llm_turn(inp["station"])


def record_chef_plan(ctx: WorkflowActivityContext, inp: dict[str, Any]) -> None:
    v = crew.verdict("chef", inp.get("output"), inp.get("error"), {})
    plan = v.get("summary") or v.get("note") or ""
    if v["source"] != "agent":
        plan = "Plan set by the house rules (the chef's agent gave no usable answer)."
    log.info("[chef] plan: %s", plan)
    world.chef_state("working", plan)


def read_verdict(ctx: WorkflowActivityContext, inp: dict[str, Any]) -> dict[str, Any]:
    v = crew.verdict(inp["station"], inp.get("output"), inp.get("error"), world.facts())
    if v["source"] != "agent":  # never present a fallback as the agent's own words
        key = "note" if v["kind"] == "blocked" else "summary"
        v[key] = f"{v.get(key) or 'Proceeding.'} (house rule)"
    log.info("[%s] %s %s", inp["station"], v["kind"], v.get("note") or v.get("summary") or "")
    return v


def record_suspension(ctx: WorkflowActivityContext, inp: dict[str, Any]) -> dict[str, Any]:
    log.info("[%s] suspend %s on %s: %s", inp["station"], inp["cls"], inp["needs"], inp["note"])
    return world.suspend(inp["station"], ctx.workflow_id, inp["cls"], inp["needs"], inp["note"])


def timers_elapsed(ctx: WorkflowActivityContext, inp: dict[str, Any]) -> None:
    _wake(world.timers_elapsed(inp["station"], inp["names"]))


def plan_steps(ctx: WorkflowActivityContext, inp: dict[str, Any]) -> list[str]:
    return world.plan_steps(inp["station"])


def do_step(ctx: WorkflowActivityContext, inp: dict[str, Any]) -> str:
    sid, step = inp["station"], inp["step"]
    log.info("[%s] step %s", sid, step)
    world.step_started(sid, step)
    time.sleep(STEP_SECONDS)  # the work itself; slow enough to watch
    _wake(world.step_done(sid, step))
    return step


def record_done(ctx: WorkflowActivityContext, inp: dict[str, Any]) -> None:
    log.info("[%s] done: %s", inp["station"], inp["summary"])
    _wake(world.done(inp["station"], inp["summary"]))
    _client().raise_workflow_event(inp["chef"], "world", data={"type": "done", "station": inp["station"]})


def apply_world_event(ctx: WorkflowActivityContext, inp: dict[str, Any]) -> dict[str, Any]:
    ev = inp["event"] or {}
    if ev.get("type") == "crash" and float(ev.get("at", 0)) > PROCESS_STARTED:
        # Like an OOM kill. A process started after the request (the restart) skips it.
        log.warning("CRASH: killing the kitchen process (requested at %s)", ev.get("at"))
        logging.shutdown()
        os._exit(1)
    if ev.get("type") == "crash":  # replayed after the restart: record what the runtime did
        world.log_suspension("runtime", "host_failure", "Kitchen process killed mid-run; restarted and resumed from Diagrid's history.")
        return {"rerun": [], "finished": False, "narrate": "", "version": 0, "order": {}}
    log.info("[world] %s", ev)
    res = world.world_event(ev, inp.get("run", ""))
    if res.get("stale"):
        return res
    _wake(res.pop("wake"))
    return res


def final_report(ctx: WorkflowActivityContext, inp: dict[str, Any]) -> dict[str, Any]:
    r = world.report()
    world.chef_state("done", "tower complete")
    o = r["order"]
    lines = [f"Croquembouche for {o.get('guests')} guests is complete ({o.get('target')} puffs)."]
    for a in r["agents"]:
        lines.append(f"- {a['id']}: {a['llm']} agent turns, {a['waits']} suspensions, {a['steps']} step runs")
    lines.append("Batches: " + ", ".join(f"{b['kind']} {b['n']}" for b in r["batches"]))
    # Shaped like Diagrid's AgentWorkflowOutput so the A2A server can return it as the answer.
    return {"final_response": "\n".join(lines), "messages": [], "iterations": 0, "status": "completed"}


# ---------------------------------------------------------------- plumbing

_wf_client: DaprWorkflowClient | None = None


def _client() -> DaprWorkflowClient:
    global _wf_client
    if _wf_client is None:
        _wf_client = DaprWorkflowClient()
    return _wf_client


def _wake(instances: list[str]) -> None:
    for i in instances:
        log.info("[wake] %s", i)
        _client().raise_workflow_event(i, "wake")


ACTIVITIES = [seed_world, check_preconditions, note_llm_turn, record_chef_plan, read_verdict, record_suspension, timers_elapsed,
              plan_steps, do_step, record_done, apply_world_event, final_report]


def register(runtime: Any, agent_workflow_name: str) -> None:
    """Register the kitchen's workflows and activities on the runner's runtime."""
    global AGENT_WORKFLOW
    AGENT_WORKFLOW = agent_workflow_name
    runtime.register_workflow(chef_workflow, name="chef_workflow")
    runtime.register_workflow(station_workflow, name="station_workflow")
    for a in ACTIVITIES:
        runtime.register_activity(a, name=a.__name__)
    world.start()
