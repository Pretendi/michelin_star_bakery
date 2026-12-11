"""Move the Diagrid connection values where they're needed, without showing them.

    uv run diagrid-env [DIAGRID_AGENT]               # DAPR_* values into .env (local runs)
    uv run nasiko-secrets NASIKO_AGENT [DIAGRID_AGENT] [--crash-demo]
                                                     # DAPR_* values into the Nasiko agent's secrets
                                                     # (NASIKO_AGENT: its name or id, see `nasiko ps`)

Both read the four values from the Diagrid CLI (`diagrid login` first):
DAPR_APP_ID is the Diagrid agent's name, DAPR_HTTP_ENDPOINT / DAPR_GRPC_ENDPOINT
come from the project, DAPR_API_TOKEN from the agent. Only names are printed,
never values, so this is safe to run from a coding agent or on a shared screen.

Options: --project NAME (default: default). DIAGRID_AGENT defaults to
michelin-brigade; use a separate one (e.g. michelin-brigade-dev) for local runs,
so a local process doesn't pick up the deployed agent's workflows.
"""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

DEFAULT_AGENT = "michelin-brigade"
KEYS = ("DAPR_APP_ID", "DAPR_HTTP_ENDPOINT", "DAPR_GRPC_ENDPOINT", "DAPR_API_TOKEN")


def _fail(msg: str) -> None:
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(1)


def _cli(*args: str) -> dict:
    """Run a CLI that prints JSON; never echo its output (it holds the token)."""
    if not shutil.which(args[0]):
        _fail(f"`{args[0]}` is not installed or not on PATH. See AGENTS.md (Install the CLIs).")
    p = subprocess.run(args, capture_output=True, text=True)
    if p.returncode != 0:
        hint = " Run `diagrid login` first." if args[0] == "diagrid" else ""
        _fail(f"`{' '.join(args[:3])} …` failed (exit {p.returncode}).{hint}\n{p.stderr.strip()[:300]}")
    try:
        return json.loads(p.stdout)
    except ValueError:
        _fail(f"`{' '.join(args[:3])} …` did not print JSON")
    raise AssertionError  # unreachable


def diagrid_values(agent: str, project: str) -> dict[str, str]:
    proj = _cli("diagrid", "project", "get", project, "-o", "json")
    ag = _cli("diagrid", "agent", "get", agent, "--project", project, "-o", "json")
    try:
        http = proj["status"]["endpoints"]["http"]["url"]
        grpc = proj["status"]["endpoints"]["grpc"]["url"]
    except (KeyError, TypeError):
        _fail(f"project {project!r} has no endpoints yet (is it ready?)")
    try:
        token = ag["status"]["appIds"][0]["status"]["apiToken"]
    except (KeyError, IndexError, TypeError):
        _fail(f"Diagrid agent {agent!r} has no API token yet. Create it with "
              f"`diagrid agent create {agent} --project {project} --wait`.")
    if not (http and grpc and token):
        _fail("a Diagrid value is empty")
    return {"DAPR_APP_ID": agent, "DAPR_HTTP_ENDPOINT": http, "DAPR_GRPC_ENDPOINT": grpc, "DAPR_API_TOKEN": token}


_PS_ROW = re.compile(r"^\s*([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\s+(\S+)", re.M)


def nasiko_agents(ps_output: str) -> list[tuple[str, str]]:
    """(id, name) rows from `nasiko ps`."""
    return _PS_ROW.findall(ps_output)


def resolve_nasiko_agent(ref: str) -> tuple[str, str]:
    """Nasiko's CLI wants the NAME for `secrets` but the ID for `stop`/`start` (by name they can
    answer 403 "you don't have permission"). Accept either and return (id, name)."""
    p = subprocess.run(["nasiko", "ps"], capture_output=True, text=True)
    if p.returncode != 0:
        _fail("`nasiko ps` failed. Is the CLI signed in (`nasiko auth login`)?")
    rows = nasiko_agents(p.stdout)
    hits = [r for r in rows if ref in r]
    if len(hits) != 1:
        names = ", ".join(n for _, n in rows) or "none"
        _fail(f"no single Nasiko agent matches {ref!r} (yours: {names}). Upload it first, or check `nasiko ps`.")
    return hits[0]


def _args(argv: list[str]) -> tuple[list[str], dict[str, str], set[str]]:
    pos, opts, flags = [], {}, set()
    it = iter(argv)
    for a in it:
        if a in ("-h", "--help"):
            print(__doc__)
            sys.exit(0)
        if a == "--project":
            opts["project"] = next(it, "")
        elif a.startswith("--"):
            flags.add(a)
        else:
            pos.append(a)
    return pos, opts, flags


def write_env(path: Path, values: dict[str, str]) -> None:
    """Set KEY=value lines in an env file: replace existing (also commented-out) ones, append the rest."""
    lines = path.read_text().splitlines() if path.exists() else []
    done = set()
    for i, line in enumerate(lines):
        m = re.match(r"^\s*#?\s*([A-Z_][A-Z0-9_]*)\s*=", line)
        if m and m[1] in values and m[1] not in done:
            lines[i] = f"{m[1]}={values[m[1]]}"
            done.add(m[1])
    lines += [f"{k}={v}" for k, v in values.items() if k not in done]
    path.write_text("\n".join(lines) + "\n")


def env_main() -> None:
    pos, opts, _ = _args(sys.argv[1:])
    agent = pos[0] if pos else DEFAULT_AGENT
    values = diagrid_values(agent, opts.get("project") or "default")
    env = Path(".env")
    if not env.exists() and Path(".env.example").exists():
        env.write_text(Path(".env.example").read_text())
    write_env(env, values)
    print(f"wrote {', '.join(KEYS)} to {env} (Diagrid agent {agent!r}; values not shown)")


def secrets_main() -> None:
    pos, opts, flags = _args(sys.argv[1:])
    if not pos:
        _fail("usage: uv run nasiko-secrets NASIKO_AGENT [DIAGRID_AGENT] [--crash-demo]  "
              "(NASIKO_AGENT: its name or id, see `nasiko ps`)")
    agent = pos[1] if len(pos) > 1 else DEFAULT_AGENT
    if not shutil.which("nasiko"):
        _fail("`nasiko` is not installed or not on PATH. See AGENTS.md (Install the CLIs).")
    agent_id, name = resolve_nasiko_agent(pos[0])
    values = diagrid_values(agent, opts.get("project") or "default")
    if "--crash-demo" in flags:
        values["CRASH_DEMO"] = "1"
    for k, v in values.items():
        p = subprocess.run(["nasiko", "secrets", "set", "--agent", name, k, v], capture_output=True, text=True)
        if p.returncode != 0:
            _fail(f"`nasiko secrets set --agent {name} {k} …` failed (exit {p.returncode}): {p.stderr.strip()[:200]}")
        print(f"set {k} on {name}")
    print(f"Done. Restart the agent so it reads them: nasiko stop {agent_id} && nasiko start {agent_id}")
