"""The world outside the kitchen: the couple, the suppliers, the chef's approvals, and chaos.

    uv run kitchen order "Wedding croquembouche for 80"
    uv run kitchen eggs                      # the egg delivery arrives
    uv run kitchen couple "It's a nut allergy, nothing with nuts at all"
    uv run kitchen approve                   # the chef approves the gold leaf
    uv run kitchen guests 120                # the guest count changes
    uv run kitchen thermometer               # a working candy thermometer arrives
    uv run kitchen crash                     # kill the kitchen process mid-run
    uv run kitchen status                    # who is doing what, and who waits on what
    uv run kitchen ui                        # serve the live graph page on :8080

Each event goes to the running order's chef workflow as an external event. The
run id comes from the graph snapshot (web/graph.json).
"""

import json
import sys
import time
import uuid
from functools import partial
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


def _send(event: dict) -> None:
    run = _snapshot().get("run")
    if not run:
        sys.exit("No order is running.")
    _client().raise_workflow_event(run, "world", data=event)
    print(f"→ {run}: {event}")


def _status() -> None:
    snap = _snapshot()
    age = time.time() - snap.get("heartbeat", 0)
    print(f"run {snap.get('run')}  kitchen {'UP' if age < 5 else f'DOWN ({age:.0f}s since heartbeat)'}")
    for n in sorted((n for n in snap["nodes"] if "Agent" in n["labels"]), key=lambda n: n["props"]["id"]):
        p = n["props"]
        cls = f" [{p['cls']}]" if p.get("cls") else ""
        print(f"  {p['id']:<15} {p['state']:<10}{cls} {p.get('note', '')}")


def _ui(port: int = 8080) -> None:
    handler = partial(SimpleHTTPRequestHandler, directory=str(WEB))
    print(f"kitchen graph on http://localhost:{port}/")
    ThreadingHTTPServer(("127.0.0.1", port), handler).serve_forever()


def main() -> None:
    args = sys.argv[1:]
    cmd = args[0] if args else "status"
    rest = " ".join(args[1:]).strip()
    if cmd == "order":
        from .kitchen import chef_workflow

        run = f"bake-{uuid.uuid4().hex[:8]}"
        _client().schedule_new_workflow(chef_workflow, input={"order": rest or "Wedding croquembouche for 80"},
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
    elif cmd == "crash":
        _send({"type": "crash", "at": time.time()})
    elif cmd == "status":
        _status()
    elif cmd == "ui":
        _ui(int(rest or 8080))
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
