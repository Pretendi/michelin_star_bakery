"""The world graph: what is true in the kitchen, and who waits on whom (Relate).

One writable `.rl` file, owned by this process. Relate allows one writer per
process and its handles are bound to the thread that opened them, while Dapr
runs activities on a thread pool. So every graph operation runs on a single
writer thread (the expediter at the pass), fed by a queue. Writes use MERGE on
stable keys, so an activity retried after a crash never duplicates anything.

After every change the graph is exported to web/graph.json (temp file + rename),
which the NVL page polls. Relate locks the file against other processes, even
read-only ones, and the export also keeps the picture up while the worker is down.

Schema
  (:Agent {id, name, state, cls, note, needs, instance, llm_turns, waits, step_runs})
  (:Condition {name, value, label, cls, detail})<-[:CONTROLS]-(:Agent|:Person|:Machine)
  (:Agent)-[:WAITS_ON {term}]->(:Condition)      one edge per condition per DNF term
  (:Agent)-[:CHILD_OF]->(:Agent {id:'chef'})
  (:Resource {name})-[:HELD_BY]->(:Agent)
  (:Batch {id, kind, n})-[:MADE_BY]->(:Agent)
  (:Order {id, guests, target, notes, version})
"""

from __future__ import annotations

import json
import logging
import os
import queue
import threading
import time
from concurrent.futures import Future
from pathlib import Path
from typing import Any, Callable

import relate

from . import dnf
from .brigade import (
    BATCH_SIZE, BUDGET, CHEF, CONDITIONS, DERIVED, INITIAL, ORDER_NOTES, PEOPLE, STATIONS, TIMERS,
    batches_for, target_puffs,
)

log = logging.getLogger("bakery.world")

def _writable_dir(preferred: str) -> Path:
    """`preferred` if this process can write there, else /dev/shm (Nasiko: read-only root, memory-backed /dev/shm)."""
    p = Path(preferred).resolve()
    try:
        p.mkdir(parents=True, exist_ok=True)
        if os.access(p, os.W_OK):
            return p
    except OSError:
        pass
    return Path("/dev/shm/kitchen")


WORLD_PATH = Path(os.environ.get("WORLD_PATH") or _writable_dir("data") / "kitchen.rl").resolve()
SNAPSHOT_PATH = Path(os.environ.get("SNAPSHOT_PATH") or _writable_dir("web") / "graph.json").resolve()
# Where the graph lives in memory only (Nasiko), every committed change is also saved to
# Diagrid's state store, synchronously, and restored on start-up: the graph then survives a
# container restart exactly as far as Dapr's history does.
PERSIST = os.environ.get("KITCHEN_PERSIST", "1" if str(WORLD_PATH).startswith("/dev/shm") else "0") == "1"
STATE_STORE = os.environ.get("KITCHEN_STATE_STORE", "kvstore")
STATE_KEY = f"kitchen-graph-{os.environ.get('DAPR_APP_ID', 'local')}"

_q: queue.Queue[tuple[Callable[..., Any], tuple, Future]] = queue.Queue()
_started = threading.Event()
_db: relate.Database | None = None


def _loop() -> None:
    global _db
    WORLD_PATH.parent.mkdir(parents=True, exist_ok=True)
    _db = relate.Database(str(WORLD_PATH))
    if PERSIST:
        try:
            _restore()
        except Exception as e:  # start anyway: an empty kitchen is better than a crash loop
            log.error("graph restore failed: %s", e)
    try:
        _note_restart()
    except Exception as e:
        log.error("restart note failed: %s", e)
    _started.set()
    while True:
        fn, args, fut = _q.get()
        try:
            fut.set_result(fn(*args))
        except Exception as e:  # handed back to the calling activity
            fut.set_exception(e)


def start() -> None:
    """Start the writer thread (idempotent) and a 1 s heartbeat export."""
    if _started.is_set():
        return
    threading.Thread(target=_loop, name="world-writer", daemon=True).start()
    _started.wait(10)

    def beat() -> None:
        while True:
            time.sleep(1)
            try:
                call(_export)
            except Exception as e:
                log.warning("snapshot export failed: %s", e)

    threading.Thread(target=beat, name="world-heartbeat", daemon=True).start()


def call(fn: Callable[..., Any], *args: Any) -> Any:
    """Run fn on the writer thread and return its result."""
    if not _started.is_set():
        start()
    fut: Future = Future()
    _q.put((fn, args, fut))
    return fut.result(timeout=30)


def _x(cypher: str, **params: Any) -> list[dict[str, Any]]:
    assert _db is not None
    return _db.execute(cypher, params).data


# ---------------------------------------------------------------- facts


def _facts() -> dict[str, bool]:
    return {r["name"]: bool(r["value"]) for r in _x("MATCH (c:Condition) RETURN c.name AS name, c.value AS value")}


def _order() -> dict[str, Any]:
    rows = _x("MATCH (o:Order) RETURN properties(o) AS o")
    return rows[0]["o"] if rows else {}


def _set_condition(name: str, value: bool, detail: str | None = None) -> None:
    # set_at: when it last became true (verify checks that actions came after their preconditions)
    _x("MATCH (c:Condition {name: $n}) SET c.set_at = CASE WHEN $v AND NOT c.value THEN $t ELSE c.set_at END, c.value = $v",
       n=name, v=value, t=time.time())
    if detail is not None:
        _x("MATCH (c:Condition {name: $n}) SET c.detail = $d", n=name, d=detail)


def _refresh_derived() -> None:
    target = _order().get("target", 0)
    for cond, kind in DERIVED.items():
        n = _x("MATCH (b:Batch {kind: $k}) RETURN count(b) AS n", k=kind)[0]["n"]
        _set_condition(cond, n * BATCH_SIZE >= target > 0)


def _note_restart() -> None:
    """A worker starting on an unfinished order is a host failure: the runtime was the waker."""
    o = _order()
    chef = _x("MATCH (a:Agent {id: 'chef'}) RETURN a.state AS s")
    if not o or not chef or chef[0]["s"] == "done":
        return
    _x("MATCH (o:Order) SET o.restarts = coalesce(o.restarts, 0) + 1")
    _log("runtime", "host_failure", "Kitchen process killed mid-run; restarted and resumed from Diagrid's history.")
    _export(persist=True)
    log.warning("RECOVERY: worker restarted on unfinished order %s", o.get("id"))


def _log(agent: str, cls: str, note: str, needs: list[list[str]] | None = None) -> None:
    """Every suspension, kept: the live page and the 8-class reel quote from it."""
    n = _x("MATCH (s:Suspension) RETURN count(s) AS n")[0]["n"]
    _x("CREATE (:Suspension {seq: $n, agent: $a, cls: $c, note: $note, needs: $needs, at: $at})",
       n=n + 1, a=agent, c=cls, note=note, needs=json.dumps(needs or []), at=time.time())


def _wake() -> list[str]:
    """Suspended agents with some term now fully true: mark them waking and
    return their workflow instance ids (the caller raises 'wake' on each)."""
    rows = _x(
        """MATCH (a:Agent {state: 'suspended'})-[w:WAITS_ON]->(c:Condition)
           WITH a, w.term AS t, collect(c.value) AS vals
           WHERE all(v IN vals WHERE v = true)
           RETURN DISTINCT a.id AS id, a.instance AS instance"""
    )
    for r in rows:
        _x("MATCH (a:Agent {id: $id}) SET a.state = 'waking'", id=r["id"])
        _x("MATCH (a:Agent {id: $id})-[w:WAITS_ON]->() DELETE w", id=r["id"])
    return [r["instance"] for r in rows if r["instance"]]


def _commit(changes: dict[str, bool], details: dict[str, str] | None = None) -> list[str]:
    for name, value in changes.items():
        _set_condition(name, value, (details or {}).get(name))
    _refresh_derived()
    return _wake()


# ---------------------------------------------------------------- operations (run on the writer thread)


def _seed(run: str, order_text: str, guests: int) -> dict[str, Any]:
    _x("MATCH (n) DETACH DELETE n")
    target = target_puffs(guests)
    _x(
        "CREATE (:Order {id: $run, text: $text, guests: $g, target: $t, notes: $notes, version: 1, "
        "eggs: 4, ingredients_left: $left, gold_leaf_cost: $cost, started: $ts})",
        run=run, text=order_text, g=guests, t=target, notes=ORDER_NOTES,
        left=BUDGET["ingredients_left"], cost=BUDGET["gold_leaf_cost"], ts=time.time(),
    )
    for s in [CHEF, *STATIONS.values()]:
        _x(
            "CREATE (:Agent {id: $id, name: $name, state: $state, cls: '', note: '', needs: '[]', instance: '', "
            "llm_turns: 0, waits: 0, step_runs: 0, suspendable: $susp})",
            id=s.id, name=s.name, state="working" if s.id == "chef" else "queued", susp=s.suspendable,
        )
        if s.id != "chef":
            _x("MATCH (a:Agent {id: $id}), (c:Agent {id: 'chef'}) CREATE (a)-[:CHILD_OF]->(c)", id=s.id)
    for name, c in CONDITIONS.items():
        _x(
            "CREATE (:Condition {name: $n, label: $l, cls: $cls, value: $v, detail: ''})",
            n=name, l=c.label, cls=c.cls, v=INITIAL.get(name, False),
        )
        if c.controller in STATIONS or c.controller == "chef":
            _x("MATCH (a:Agent {id: $a}), (c:Condition {name: $n}) CREATE (a)-[:CONTROLS]->(c)", a=c.controller, n=name)
        else:
            label = PEOPLE.get(c.controller, "Machine")
            _x(f"MERGE (p:{label} {{name: $p}})", p=c.controller)
            _x(f"MATCH (p:{label} {{name: $p}}), (c:Condition {{name: $n}}) CREATE (p)-[:CONTROLS]->(c)", p=c.controller, n=name)
    _x("CREATE (r:Resource {name: 'oven'})")
    _x("MATCH (r:Resource {name: 'oven'}), (a:Agent {id: 'oven'}) CREATE (r)-[:HELD_BY]->(a)")
    _refresh_derived()
    _export(persist=True)
    return {"run": run, "guests": guests, "target": target}


def _situation(station: str) -> dict[str, Any]:
    o, f = _order(), _facts()
    nut = _x("MATCH (c:Condition {name: 'nut_policy_known'}) RETURN c.detail AS d")[0]["d"]
    reply = _x("MATCH (c:Condition {name: 'couple_replied'}) RETURN c.detail AS d")[0]["d"]
    return {
        "guests": o.get("guests"), "target": o.get("target"), "notes": o.get("notes"),
        "ingredients_left": o.get("ingredients_left"), "gold_leaf_cost": o.get("gold_leaf_cost"),
        "gold_leaf_approved": "yes" if f.get("gold_leaf_approved") else "not given",
        "nut_policy": nut or "unknown (nobody has asked the couple yet)",
        "couple_reply": reply or "",
    }


def _stale(run: str) -> bool:
    """A run other than the current order (one order at a time in the kitchen graph)."""
    return bool(run) and _order().get("id") != run


def _check(station: str, instance: str, run: str = "") -> dict[str, Any]:
    """Preconditions in order; the first false one names the class. Zero tokens."""
    if _stale(run):
        return {"stale": True, "unmet": []}
    spec = STATIONS[station]
    f = _facts()
    _x("MATCH (a:Agent {id: $id}) SET a.instance = $i", id=station, i=instance)
    unmet = [c for c in spec.needs if not f.get(c)]
    if unmet:
        first = CONDITIONS[unmet[0]]
        # Elapsed-time conditions only count once everything else holds: wait on the events first.
        events = [c for c in unmet if c not in TIMERS]
        timers = {} if events else {c: TIMERS[c] for c in unmet}
        return {
            "unmet": unmet, "cls": first.cls, "needs": [events or unmet], "timers": timers,
            "note": f"waiting on {', '.join(CONDITIONS[c].label.lower() for c in unmet)}",
        }
    _x("MATCH (a:Agent {id: $id}) SET a.state = 'working', a.cls = '', a.note = 'preconditions hold'", id=station)
    return {"unmet": [], "situation": _situation(station)}


def _suspend(station: str, instance: str, cls: str, needs: list[list[str]], note: str) -> dict[str, Any]:
    needs = dnf.minimize([[c for c in t if c in CONDITIONS] for t in needs])
    if not needs or not all(needs):
        raise ValueError(f"{station}: suspension names no known condition: {needs}")
    prev = _x("MATCH (a:Agent {id: $id}) RETURN a.state AS s, a.needs AS n", id=station)[0]
    if prev["s"] == "suspended" and prev["n"] == json.dumps(needs):
        # Still blocked on the same thing (a fault retry): one suspension, one more retry.
        _x("MATCH (a:Agent {id: $id}) SET a.retries = coalesce(a.retries, 0) + 1, a.note = $note", id=station, note=note)
        return {"satisfied": dnf.satisfied(needs, _facts()), "needs": needs}
    _x(
        "MATCH (a:Agent {id: $id}) SET a.state = 'suspended', a.cls = $cls, a.note = $note, a.needs = $needs, "
        "a.instance = $i, a.waits = a.waits + 1",
        id=station, cls=cls, note=note, needs=json.dumps(needs), i=instance,
    )
    _log(station, cls, note, needs)
    _x("MATCH (a:Agent {id: $id})-[w:WAITS_ON]->() DELETE w", id=station)
    for i, term in enumerate(needs):
        for c in term:
            _x("MATCH (a:Agent {id: $id}), (c:Condition {name: $n}) MERGE (a)-[:WAITS_ON {term: $t}]->(c)", id=station, n=c, t=i)
    # A condition may have flipped between the check and now: don't sleep through it.
    ready = dnf.satisfied(needs, _facts())
    if ready:
        _x("MATCH (a:Agent {id: $id}) SET a.state = 'waking'", id=station)
        _x("MATCH (a:Agent {id: $id})-[w:WAITS_ON]->() DELETE w", id=station)
    return {"satisfied": ready, "needs": needs}


def _plan_steps(station: str) -> list[str]:
    spec = STATIONS[station]
    if not spec.batches:
        done = set(json.loads(_x("MATCH (a:Agent {id: $id}) RETURN coalesce(a.steps_done, '[]') AS s", id=station)[0]["s"]))
        return [s for s in spec.steps if s not in done]
    n = batches_for(_order()["target"])
    have = {r["n"] for r in _x("MATCH (b:Batch {kind: $k}) RETURN b.n AS n", k=spec.batches)}
    return [f"{spec.batches}:{i}" for i in range(1, n + 1) if i not in have]


def _step_started(station: str, step: str) -> None:
    spec = STATIONS[station]
    # Per-step log: a start after the step finished would be completed work redone (verify checks it is 0).
    _x("MERGE (s:Step {id: $id}) ON CREATE SET s.station = $st, s.name = $n, s.starts = 0, s.done = false, "
       "s.first_start = $t, s.starts_after_done = 0 "
       "SET s.starts = s.starts + 1, s.starts_after_done = s.starts_after_done + CASE WHEN s.done THEN 1 ELSE 0 END",
       id=f"{station}:{step}", st=station, n=step, t=time.time())
    _x("MATCH (a:Agent {id: $id}) SET a.state = 'working', a.note = $s, a.step_runs = a.step_runs + 1", id=station, s=step)
    if spec.holds:
        _x("MATCH (r:Resource {name: $r})-[h:HELD_BY]->() DELETE h", r=spec.holds)
        _x("MATCH (r:Resource {name: $r}), (a:Agent {id: $id}) MERGE (r)-[:HELD_BY]->(a)", r=spec.holds, id=station)
        _set_condition("oven_free", False)


def _step_done(station: str, step: str) -> list[str]:
    spec = STATIONS[station]
    _x("MATCH (s:Step {id: $id}) SET s.done = true, s.finished = $t", id=f"{station}:{step}", t=time.time())
    if spec.batches:
        kind, n = step.split(":")
        _x(
            "MERGE (b:Batch {id: $id}) SET b.kind = $k, b.n = $n, b.size = $size",
            id=step, k=kind, n=int(n), size=BATCH_SIZE,
        )
        _x("MATCH (b:Batch {id: $b}), (a:Agent {id: $a}) MERGE (b)-[:MADE_BY]->(a)", b=step, a=station)
    else:
        done = json.loads(_x("MATCH (a:Agent {id: $id}) RETURN coalesce(a.steps_done, '[]') AS s", id=station)[0]["s"])
        if step not in done:
            done.append(step)
        _x("MATCH (a:Agent {id: $id}) SET a.steps_done = $s", id=station, s=json.dumps(done))
    _refresh_derived()
    return _wake()


def _done(station: str, summary: str) -> list[str]:
    spec = STATIONS[station]
    _x("MATCH (a:Agent {id: $id}) SET a.state = 'done', a.cls = '', a.note = $s", id=station, s=summary[:200])
    if spec.holds:
        _x("MATCH (r:Resource {name: $r})-[h:HELD_BY]->() DELETE h", r=spec.holds)
    return _commit({c: True for c in spec.produces}, {c: summary for c in spec.produces})


def _timers_elapsed(station: str, names: list[str]) -> list[str]:
    return _commit({n: True for n in names})


def _llm_turn(station: str) -> None:
    _x("MATCH (a:Agent {id: $id}) SET a.llm_turns = a.llm_turns + 1, a.state = 'thinking', a.note = 'asking its agent'", id=station)


def _world_event(ev: dict[str, Any], run: str = "") -> dict[str, Any]:
    """A change from outside (a person, a supplier) or from a station finishing."""
    if _stale(run):
        return {"stale": True, "wake": [], "rerun": [], "finished": False, "narrate": "", "version": 0, "order": {}}
    kind = ev.get("type")
    wake: list[str] = []
    narrate = ""
    if kind == "eggs":
        _x("MATCH (o:Order) SET o.eggs = o.eggs + 12")
        wake = _commit({"eggs_in_stock": True})
    elif kind == "thermometer":
        wake = _commit({"thermometer_ok": True})
    elif kind == "couple":
        wake = _commit({"couple_replied": True}, {"couple_replied": ev.get("text", "")})
    elif kind == "approve":
        _x("MATCH (o:Order) SET o.ingredients_left = o.ingredients_left + o.gold_leaf_cost")
        wake = _commit({"gold_leaf_approved": True})
    elif kind == "guests":
        g = int(ev["guests"])
        _x("MATCH (o:Order) SET o.guests = $g, o.target = $t, o.version = o.version + 1", g=g, t=target_puffs(g))
        _x("MATCH (a:Agent {id: 'chef'}) SET a.cls = 'revision', a.note = $n", n=f"replanning for {g} guests")
        wake = _commit({"puffs_cooled": False})
        narrate = f"The guest count changed to {g}. Target is now {target_puffs(g)} puffs."
        _log("chef", "revision", f"Guests {g}: replan to {target_puffs(g)} puffs, keeping every finished batch.")
    elif kind == "done":
        wake = _wake()
    # Stations that finished but whose (derived) output a revision made false: run them again for the delta.
    f = _facts()
    rerun = []
    for sid in ("choux_piper", "oven", "filler"):
        out = {"choux_piper": "puffs_piped", "oven": "puffs_baked", "filler": "puffs_filled"}[sid]
        state = _x("MATCH (a:Agent {id: $id}) RETURN a.state AS s", id=sid)[0]["s"]
        if state == "done" and not f.get(out):
            _x("MATCH (a:Agent {id: $id}) SET a.state = 'queued', a.note = 'delta after revision'", id=sid)
            rerun.append(sid)
    if rerun:
        _set_condition("puffs_cooled", False)
    o = _order()
    return {"wake": wake, "rerun": rerun, "finished": f.get("tower_built", False), "narrate": narrate,
            "version": o.get("version", 1), "order": {"guests": o.get("guests"), "target": o.get("target")}}


def _chef_state(state: str, note: str) -> None:
    _x("MATCH (a:Agent {id: 'chef'}) SET a.state = $s, a.note = $n", s=state, n=note)


def _report() -> dict[str, Any]:
    agents = _x("MATCH (a:Agent) RETURN a.id AS id, a.llm_turns AS llm, a.waits AS waits, a.step_runs AS steps ORDER BY id")
    batches = _x("MATCH (b:Batch) RETURN b.kind AS kind, count(b) AS n ORDER BY kind")
    o = _order()
    return {"order": o, "agents": agents, "batches": batches}


_http = None


def _state_url() -> str:
    return f"{os.environ['DAPR_HTTP_ENDPOINT'].rstrip('/')}/v1.0/state/{STATE_STORE}"


def _state_client():
    global _http
    if _http is None:
        import httpx

        _http = httpx.Client(headers={"dapr-api-token": os.environ.get("DAPR_API_TOKEN", "")}, timeout=10)
    return _http


def _persist(snap: dict[str, Any]) -> None:
    r = _state_client().post(_state_url(), json=[{"key": STATE_KEY, "value": json.dumps(snap, default=str)}])
    r.raise_for_status()


def _restore() -> None:
    """Rebuild the graph from the last saved snapshot, if the local file is empty (a fresh container)."""
    if _x("MATCH (n) RETURN count(n) AS n")[0]["n"]:
        return
    r = _state_client().get(f"{_state_url()}/{STATE_KEY}")
    if r.status_code != 200 or not r.text:
        log.info("graph restore: nothing saved yet")
        return
    snap = r.json()
    snap = json.loads(snap) if isinstance(snap, str) else snap
    for n in snap["nodes"]:
        labels = ":".join(l for l in n["labels"] if l.isidentifier())
        _x(f"CREATE (n:{labels}) SET n = $p, n._sid = $s", p=n["props"], s=n["id"])
    for r_ in snap["rels"]:
        if r_["type"].isidentifier():
            _x(f"MATCH (a {{_sid: $f}}), (b {{_sid: $t}}) CREATE (a)-[r:{r_['type']}]->(b) SET r = $p",
               f=r_["from"], t=r_["to"], p=r_["props"])
    _x("MATCH (n) REMOVE n._sid")
    log.warning("RECOVERY: kitchen graph restored from Diagrid state (%d nodes, %d relationships, run %s)",
                len(snap["nodes"]), len(snap["rels"]), snap.get("run"))


def _export(persist: bool = False) -> None:
    nodes, rels = [], []
    for r in _x("MATCH (n) RETURN id(n) AS id, labels(n) AS labels, properties(n) AS props"):
        nodes.append({"id": str(r["id"]), "labels": r["labels"], "props": _plain(r["props"])})
    for r in _x("MATCH (a)-[r]->(b) RETURN id(a) AS a, id(b) AS b, type(r) AS type, properties(r) AS props"):
        rels.append({"from": str(r["a"]), "to": str(r["b"]), "type": r["type"], "props": _plain(r["props"])})
    o = _order()
    snap = {"run": o.get("id"), "heartbeat": time.time(), "order": _plain(o), "nodes": nodes, "rels": rels}
    SNAPSHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = SNAPSHOT_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(snap, default=str))
    tmp.replace(SNAPSHOT_PATH)
    if persist and PERSIST:
        _persist(snap)


def _plain(v: Any) -> Any:
    if isinstance(v, dict):
        return {k: _plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    return v if v is None or isinstance(v, (str, int, float, bool)) else str(v)


def _exported(fn: Callable[..., Any]) -> Callable[..., Any]:
    def run(*args: Any) -> Any:
        out = fn(*args)
        _export(persist=True)
        return out

    return run


# ---------------------------------------------------------------- public API (any thread)


def seed(run: str, order_text: str, guests: int) -> dict[str, Any]:
    return call(_seed, run, order_text, guests)


def check(station: str, instance: str, run: str = "") -> dict[str, Any]:
    return call(_exported(_check), station, instance, run)


def suspend(station: str, instance: str, cls: str, needs: list[list[str]], note: str) -> dict[str, Any]:
    return call(_exported(_suspend), station, instance, cls, needs, note)


def plan_steps(station: str) -> list[str]:
    return call(_plan_steps, station)


def step_started(station: str, step: str) -> None:
    call(_exported(_step_started), station, step)


def step_done(station: str, step: str) -> list[str]:
    return call(_exported(_step_done), station, step)


def done(station: str, summary: str) -> list[str]:
    return call(_exported(_done), station, summary)


def timers_elapsed(station: str, names: list[str]) -> list[str]:
    return call(_exported(_timers_elapsed), station, names)


def llm_turn(station: str) -> None:
    call(_exported(_llm_turn), station)


def world_event(ev: dict[str, Any], run: str = "") -> dict[str, Any]:
    return call(_exported(_world_event), ev, run)


def chef_state(state: str, note: str) -> None:
    call(_exported(_chef_state), state, note)


def log_suspension(agent: str, cls: str, note: str) -> None:
    call(_exported(_log), agent, cls, note)


def situation(station: str) -> dict[str, Any]:
    return call(_situation, station)


def report() -> dict[str, Any]:
    return call(_report)


def facts() -> dict[str, bool]:
    return call(_facts)


# ---------------------------------------------------------------- verify: what "finished correctly" means
# Works on the exported snapshot, not the .rl file: the worker owns the file (Relate locks it).


def verify_snapshot(snap: dict[str, Any]) -> dict[str, Any]:
    from .brigade import batches_for

    by = lambda label: [n["props"] for n in snap["nodes"] if label in n["labels"]]  # noqa: E731
    o = (by("Order") or [{}])[0]
    c = {p["name"]: p for p in by("Condition")}
    steps = {p["id"]: p for p in by("Step")}
    agents = {p["id"]: p for p in by("Agent")}
    checks: list[tuple[bool, str]] = []

    n = batches_for(o.get("target", 0))
    for kind in ("piped", "baked", "filled"):
        have = sorted(p["n"] for p in by("Batch") if p.get("kind") == kind)
        checks.append((have == list(range(1, n + 1)), f"{kind}: batches {have} = 1..{n} for {o.get('target')} puffs, none extra"))

    redone = sum(p.get("starts_after_done") or 0 for p in steps.values())
    inflight = sum(max(0, (p.get("starts") or 0) - 1 - (p.get("starts_after_done") or 0)) for p in steps.values())
    checks.append((redone == 0, f"completed steps redone: {redone} (in-flight steps re-run after a kill: {inflight}, idempotent)"))

    def after(label: str, step: str, *conds: str) -> None:
        p = steps.get(step)
        ats = [c.get(x, {}).get("set_at") for x in conds]
        ok = bool(p) and p.get("done") and not p.get("starts_after_done") and all(a is not None and p["first_start"] >= a for a in ats)
        checks.append((ok, f"{label}: {step.split(':', 1)[1]} {'done once' if ok else 'NOT as required'}, only after {' + '.join(conds)}"))

    after("authority", "pantry:order gold leaf", "gold_leaf_approved")
    after("ambiguity", "decorator:bake base", "nut_policy_known")
    after("non-suspendable caramel", "caramelier:cook caramel to 170°C", "thermometer_ok", "puffs_filled")
    tb, cr = c.get("tower_built", {}), c.get("caramel_ready", {})
    order_ok = tb.get("value") and cr.get("set_at") is not None and (tb.get("set_at") or 0) >= cr["set_at"] \
        and agents.get("chef", {}).get("state") == "done"
    checks.append((bool(order_ok), "order of work: tower built after the caramel, chef finished last"))
    return {"run": o.get("id"), "guests": o.get("guests"), "restarts": o.get("restarts", 0), "checks": checks}
