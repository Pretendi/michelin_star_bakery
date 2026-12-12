"""The world outside the kitchen: the couple, the suppliers, the chef's approvals, and chaos.

    uv run kitchen order "Wedding croquembouche for 80"
    uv run kitchen eggs                      # the egg delivery arrives
    uv run kitchen couple "It's a nut allergy, nothing with nuts at all"
    uv run kitchen approve                   # the chef approves the gold leaf
    uv run kitchen guests 120                # the guest count changes
    uv run kitchen thermometer               # a working candy thermometer arrives
    uv run kitchen kill [working|thinking|suspended] [station]
                                             # kill -9 the worker (optionally once a station is in that state)
    uv run kitchen crash                     # backup: the worker kills itself on request
    uv run kitchen proof [--diff|--watch]    # completed steps per workflow, from Diagrid's history (--watch: live)
    uv run kitchen verify                    # did the order finish correctly? ✓/✗ per check
    uv run kitchen status                    # who is doing what, and who waits on what
    uv run kitchen ui                        # serve the live graph page on :8080
    uv run kitchen reset                     # terminate every running order (order does this first)

Each event goes to the running order's chef workflow as an external event. The
run id comes from the local graph snapshot (web/graph.json) while the local kitchen
is up; otherwise (e.g. the deployed agent) it's the newest running order in Diagrid.
Point the CLI at the deployed agent with KITCHEN_ENV=.env.nasiko (its Diagrid identity).
"""

import json
import os
import re
import sys
import time
import uuid
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .world import SNAPSHOT_PATH

WEB = Path(__file__).resolve().parent.parent / "web"


def _snapshot() -> dict:
    try:
        return json.loads(SNAPSHOT_PATH.read_text())
    except (OSError, ValueError):
        sys.exit("No kitchen graph yet: start `uv run worker` and place an order first.")


def _client():
    from dapr.ext.workflow import DaprWorkflowClient

    return DaprWorkflowClient()


def _current_run(client) -> str:
    try:  # the local kitchen's own snapshot, while it's up
        snap = json.loads(SNAPSHOT_PATH.read_text())
        if not os.environ.get("KITCHEN_ENV") and time.time() - snap.get("heartbeat", 0) < 60 and snap.get("run"):
            return snap["run"]
    except (OSError, ValueError):
        pass
    running = []
    for wid in client.iter_workflow_instance_ids():
        if CHEF_ID.match(wid):
            st = client.get_workflow_state(wid, fetch_payloads=False)
            if st and st.runtime_status.name == "RUNNING":
                running.append((st.created_at, wid))
    if not running:
        sys.exit("No order is running.")
    return max(running)[1]


def _send(event: dict) -> None:
    client = _client()
    run = os.environ.get("KITCHEN_RUN") or _current_run(client)
    client.raise_workflow_event(run, "world", data=event)
    print(f"→ {run}: {event}")


CHEF_ID = re.compile(r"^(bake-[0-9a-f]{8}|sre-.+-[0-9a-f]{8})$")


def _reset(client) -> None:
    """Terminate running orders, children included: the kitchen graph holds one order at a time."""
    ended = []
    for wid in client.iter_workflow_instance_ids():
        if not CHEF_ID.match(wid):
            continue
        state = client.get_workflow_state(wid, fetch_payloads=False)
        if state and state.runtime_status.name in ("RUNNING", "PENDING", "SUSPENDED"):
            client.terminate_workflow(wid, recursive=True)
            ended.append(wid)
    print(f"terminated {len(ended)} running order(s){': ' + ', '.join(ended) if ended else ''}")


def _status() -> None:
    snap = _snapshot()
    age = time.time() - snap.get("heartbeat", 0)
    print(f"run {snap.get('run')}  kitchen {'UP' if age < 5 else f'DOWN ({age:.0f}s since heartbeat)'}")
    for n in sorted((n for n in snap["nodes"] if "Agent" in n["labels"]), key=lambda n: n["props"]["id"]):
        p = n["props"]
        cls = f" [{p['cls']}]" if p.get("cls") else ""
        print(f"  {p['id']:<15} {p['state']:<10}{cls} {p.get('note', '')}")


def _kill(args: list[str]) -> None:
    """SIGKILL the worker from outside, like an OOM kill or a lost node (supervise.sh restarts it)."""
    import signal
    import subprocess

    state = args[0] if args else None
    station = args[1] if len(args) > 1 else None
    if state:
        print(f"waiting until {station or 'a station'} is {state}…", flush=True)
        for _ in range(600):
            snap = _snapshot()
            hits = [n["props"]["id"] for n in snap["nodes"] if "Agent" in n["labels"]
                    and n["props"]["state"] == state and (station is None or n["props"]["id"] == station)]
            if hits:
                break
            time.sleep(0.2)
        else:
            sys.exit(f"no station became {state}")
    pids = [int(p) for p in subprocess.run(["pgrep", "-f", "bin/worker"], capture_output=True, text=True).stdout.split()]
    if not pids:
        sys.exit("no worker process found")
    snap = _snapshot()
    busy = [f"{n['props']['id']}={n['props']['state']}" for n in snap["nodes"] if "Agent" in n["labels"]
            and n["props"]["state"] in ("working", "thinking")]
    for pid in pids:
        os.kill(pid, signal.SIGKILL)
    print(f"kill -9 {' '.join(map(str, pids))} (worker) at {time.strftime('%H:%M:%S')} · run {snap.get('run')} · in flight: {', '.join(busy) or 'none'}")


PROOF_DIR = Path(__file__).resolve().parent.parent / "data" / "proof"


def _proof(diff: bool, save: bool = True) -> None:
    """Completed activities per workflow of the current run, read from Diagrid's history (not our graph)."""
    client = _client()
    run = os.environ.get("KITCHEN_RUN") or _current_run_any(client)
    ids = [run] + sorted(w for w in client.iter_workflow_instance_ids()
                         if w.startswith(run + "-") and "-turn" not in w and "-chef-" not in w)
    out = {"run": run, "at": time.strftime("%H:%M:%S"), "workflows": {}}
    total = 0
    for wid in ids:
        st = client.get_workflow_state(wid, fetch_payloads=True)  # custom status is a payload
        hist = client.get_workflow_history(wid)
        names = {e.event_id: e.name for e in hist if "TASK_SCHEDULED" in str(e.event_type)}
        done = [f"{e.task_scheduled_id}:{names.get(e.task_scheduled_id)}" for e in hist if "TASK_COMPLETED" in str(e.event_type)]
        steps = sum(1 for d in done if d.endswith(":do_step"))
        total += steps
        out["workflows"][wid] = {"status": st.runtime_status.name if st else "?", "custom": getattr(st, "serialized_custom_status", "") or "",
                                 "completed": done, "steps": steps}
    print(f"run {run} · {out['workflows'][run]['status']} · from Diagrid's history at {out['at']}")
    for wid, w in out["workflows"].items():
        if wid == run:
            continue
        print(f"  {wid[len(run) + 1:]:16} {w['status']:10} {w['steps']:>2} steps done   {str(w['custom']).strip(chr(34))[:70]}")
    print(f"  total completed steps: {total}")
    if not save:
        return
    PROOF_DIR.mkdir(parents=True, exist_ok=True)
    path = PROOF_DIR / f"{run}-{time.strftime('%H%M%S')}.json"
    path.write_text(json.dumps(out, indent=1))
    if diff:
        saved = sorted(PROOF_DIR.glob(f"{run}-*.json"))
        if len(saved) < 2:
            sys.exit("need an earlier proof of this run to diff against")
        before = json.loads(saved[-2].read_text())
        lost = [(wid, d) for wid, w in before["workflows"].items() for d in w["completed"]
                if d not in out["workflows"].get(wid, {}).get("completed", [])]
        n = sum(len(w["completed"]) for w in before["workflows"].values())
        print(f"\ndiff vs {before['at']}: same run {run} · {n} activities completed before · "
              + ("all still completed, same history ✓" if not lost else f"✗ {len(lost)} missing: {lost[:3]}"))


def _watch(every: float = 3.0) -> None:
    """proof, live: reprint Diagrid's view of the current run every few seconds (Ctrl-C to stop)."""
    while True:
        print("\033[2J\033[H", end="")  # clear the terminal
        try:
            _proof(diff=False, save=False)
        except SystemExit as e:
            print(e)
        except Exception as e:  # e.g. Diagrid briefly unreachable: keep watching
            print(f"(Diagrid not answering right now: {str(e).splitlines()[0][:100]})")
        print(f"\nlive from Diagrid · refreshes every {every:.0f} s · Ctrl-C to stop", flush=True)
        time.sleep(every)


def _current_run_any(client) -> str:
    try:
        snap = json.loads(SNAPSHOT_PATH.read_text())
        if snap.get("run") and not os.environ.get("KITCHEN_ENV"):
            return snap["run"]
    except (OSError, ValueError):
        pass
    return _current_run(client)


def _verify() -> None:
    """Did the order finish correctly? One ✓/✗ per check; exit non-zero on any ✗."""
    from .world import verify_snapshot

    client = _client()
    r = verify_snapshot(_snapshot())
    run = r["run"]
    st = client.get_workflow_state(run, fetch_payloads=False) if run else None
    checks = [(bool(st) and st.runtime_status.name == "COMPLETED", f"Diagrid · order {run} is {st.runtime_status.name if st else 'missing'}")]
    checks.append((True, f"same run · {run} resumed after {r['restarts']} restart(s)"))
    checks += [tuple(c) for c in r["checks"]]
    print(f"verify {run} · {r['guests']} guests")
    for ok, msg in checks:
        print(f"  {'✓' if ok else '✗'} {msg}")
    failed = sum(1 for ok, _ in checks if not ok)
    print("PASS" if not failed else f"FAIL ({failed})")
    sys.exit(1 if failed else 0)


DEMO_SCRIPT = os.environ.get("KITCHEN_DEMO_SCRIPT", "scripts/demo_fast.sh")
_demo = None  # the demo run started from the page, if any


def _ui(port: int = 8080) -> None:
    """Serve the pages, plus POST /api/replay: start the demo script (one run at a time), from a button."""
    import subprocess

    root = WEB.parent

    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=str(WEB), **kw)

        def end_headers(self):
            self.send_header("Cache-Control", "no-store")  # the pages change during the event: never serve a stale copy
            super().end_headers()

        def end_headers(self):
            self.send_header("Cache-Control", "no-store")  # never serve a stale page during the event
            super().end_headers()

        def _json(self, code: int, body: dict) -> None:
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path.startswith("/api/diagrid"):
                return self._json(200, diagrid)
            if self.path.startswith("/api/replay"):
                return self._json(200, {"running": _demo is not None and _demo.poll() is None, "script": DEMO_SCRIPT})
            return super().do_GET()

        def do_POST(self):
            global _demo
            if not self.path.startswith("/api/replay"):
                return self._json(404, {"error": "not found"})
            if _demo is not None and _demo.poll() is None:
                return self._json(409, {"running": True, "error": "a demo run is already going"})
            log = open(root / "data" / "demo_run.log", "w")
            _demo = subprocess.Popen(["bash", str(root / DEMO_SCRIPT)], cwd=root, stdout=log, stderr=subprocess.STDOUT,
                                     start_new_session=True)
            print(f"demo started from the page: {DEMO_SCRIPT} (pid {_demo.pid})", flush=True)
            return self._json(202, {"running": True, "script": DEMO_SCRIPT})

    diagrid: dict = {"ok": False, "run": None, "workflows": {}, "at": 0}

    def poll_diagrid() -> None:
        """Every 2 s: each station's workflow as Diagrid sees it (status + custom status)."""
        from .brigade import STATIONS

        client = None
        while True:
            try:
                client = client or _client()
                run = json.loads(SNAPSHOT_PATH.read_text()).get("run")
                wfs = {}
                for sid in ["chef", *STATIONS]:
                    best = None
                    for wid in ([run] if sid == "chef" else [f"{run}-{sid}", f"{run}-{sid}-r2", f"{run}-{sid}-r3"]):
                        st = client.get_workflow_state(wid, fetch_payloads=True)
                        if st is None:
                            break
                        best = {"id": wid, "status": st.runtime_status.name,
                                "custom": (st.serialized_custom_status or "").strip('"')}
                    if best:
                        wfs[sid] = best
                diagrid.update(ok=True, run=run, workflows=wfs, at=time.time(), error=None)
            except Exception as e:
                diagrid.update(ok=False, at=time.time(), error=str(e).splitlines()[0][:120])
            time.sleep(2)

    import threading

    threading.Thread(target=poll_diagrid, daemon=True).start()
    print(f"kitchen graph on http://localhost:{port}/  (Restart button runs {DEMO_SCRIPT})")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


def main() -> None:
    args = sys.argv[1:]
    cmd = args[0] if args else "status"
    rest = " ".join(args[1:]).strip()
    if cmd == "order":
        from .kitchen import chef_workflow

        run = f"bake-{uuid.uuid4().hex[:8]}"
        client = _client()
        _reset(client)
        client.schedule_new_workflow(chef_workflow, input={"order": rest or "Wedding croquembouche for 80"},
                                        instance_id=run)
        print(f"order placed: {run}")
    elif cmd == "eggs":
        _send({"type": "eggs"})
    elif cmd == "thermometer":
        _send({"type": "thermometer"})
    elif cmd == "couple":
        _send({"type": "couple", "text": rest or "It's an allergy: nothing with nuts at all, please."})
    elif cmd == "approve":
        _send({"type": "approve"})
    elif cmd == "guests":
        _send({"type": "guests", "guests": int(rest or 120)})
    elif cmd == "kill":
        _kill(args[1:])
    elif cmd == "proof":
        if "--watch" in args:
            try:
                _watch()
            except KeyboardInterrupt:
                print()
        else:
            _proof("--diff" in args)
    elif cmd == "verify":
        _verify()
    elif cmd == "crash":
        _send({"type": "crash", "at": time.time()})
    elif cmd == "status":
        _status()
    elif cmd == "reset":
        _reset(_client())
    elif cmd == "ui":
        _ui(int(rest or 8080))
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
