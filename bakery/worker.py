"""Run the kitchen: the Dapr workflow runtime with every station, and the world graph.

    uv run worker

Kill it at any point (or `uv run kitchen crash`) and start it again: Diagrid
replays each workflow from its history and the brigade carries on where it was.
"""

import signal
import sys
import threading

from .durable import DurableAgent
from .logs import setup_logging


def main() -> None:
    setup_logging()
    agent = DurableAgent()
    try:
        agent.start()
    except RuntimeError as e:
        sys.exit(f"\n✖ {e}")
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    print("kitchen open: waiting for orders (uv run kitchen order \"Wedding croquembouche for 80\")", flush=True)
    stop.wait()
    agent.shutdown()


if __name__ == "__main__":
    main()
