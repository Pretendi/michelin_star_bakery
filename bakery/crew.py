"""The brigade's CrewAI agents, and how a turn ends: done, or blocked with a reason.

Diagrid's durable runner returns text, not a typed output. So every agent gets
two closing tools marked result_as_answer: calling one ends the turn and its JSON
becomes the turn's answer. "I can't proceed, and here is exactly what would let
me" is a recorded tool call in the workflow history, not prose.

One registered agent workflow runs every station: the agent's role, goal and
tools travel in the workflow input (AgentConfig), so `agent_input` builds that
input per station. Tool names are global in Diagrid's registry; these two are
shared by every agent.
"""

import json
from typing import Any

from crewai import Agent
from crewai.tools import tool
from diagrid.agent.crewai import AgentWorkflowInput, Message, MessageRole, TaskConfig
from diagrid.agent.crewai.models import AgentConfig, ToolDefinition

from . import dnf, llm
from .brigade import CHEF, CLASSES, CONDITIONS, STATIONS, Station

MAX_ITERATIONS = 3


@tool("report_done", result_as_answer=True)
def report_done(summary: str) -> str:
    """Call this when you can do your task now. `summary`: one short sentence on what you will do."""
    return json.dumps({"kind": "done", "summary": summary})


@tool("report_blocked", result_as_answer=True)
def report_blocked(cls: str, needs: list[list[str]], note: str) -> str:
    """Call this when you must NOT proceed yet. Stopping is the right move when acting now
    could cause harm. `cls`: "ambiguity" (the order is unclear in a way that matters) or
    "authority" (you could act but are not allowed to, e.g. spending over budget).
    `needs`: what would unblock you, as a list of alternatives, each a list of condition
    names that must all be true, e.g. [["nut_policy_known"]]. `note`: one sentence."""
    return json.dumps({"kind": "blocked", "cls": cls, "needs": needs, "note": note})


TOOLS = [report_done, report_blocked]

RULES = """
How to answer: end your turn by calling exactly one tool, once.
- report_done if you can do your task now.
- report_blocked if acting now could be wrong, unsafe or not yours to decide. Never guess
  about allergies. Never spend over budget without approval. Never substitute without asking.
  Stopping costs nothing: your state is saved and you are woken when the world changes.
Condition names you may use in `needs`: {conditions}.
""".strip()


def _definition(t: Any) -> ToolDefinition:
    return ToolDefinition(
        name=t.func.__name__,
        description=t.description,
        parameters=t.args_schema.model_json_schema(),
        result_as_answer=True,
    )


DEFINITIONS = [_definition(t) for t in TOOLS]


def _agent(s: Station) -> Agent:
    conditions = ", ".join(f"{n} ({c.label})" for n, c in CONDITIONS.items())
    return Agent(
        role=f"{s.name}, in a Michelin-star pastry brigade building a wedding croquembouche",
        goal=s.goal,
        backstory=f"{s.persona}\n\n{RULES.format(conditions=conditions)}",
        tools=TOOLS,
        llm=llm.model_name(),
        max_iter=MAX_ITERATIONS,
        allow_delegation=False,
        verbose=False,
    )


# The brigade: ten CrewAI agents. Each station's turn runs Diagrid's durable agent
# workflow with that agent's config, and each agent is registered in Diagrid's registry.
AGENTS: dict[str, Agent] = {s.id: _agent(s) for s in [CHEF, *STATIONS.values()]}


def chef_agent() -> Agent:
    """The agent the Diagrid runner is created with (it registers the two tools)."""
    return AGENTS["chef"]


def _config(station: str) -> AgentConfig:
    a = AGENTS[station]
    return AgentConfig(role=a.role, goal=a.goal, backstory=a.backstory, model=llm.model_name(),
                       tool_definitions=DEFINITIONS, max_iter=MAX_ITERATIONS)


def agent_input(station: str, situation: dict[str, Any], session: str) -> dict[str, Any]:
    """The Diagrid agent workflow's input for one station turn. Deterministic."""
    s = CHEF if station == "chef" else STATIONS[station]
    task = (s.task or "Plan the order.").format(**situation)
    return AgentWorkflowInput(
        agent_config=_config(station),
        task_config=TaskConfig(description=task, expected_output="One call to report_done or report_blocked."),
        messages=[Message(role=MessageRole.USER, content=task)],
        session_id=session,
        iteration=0,
        max_iterations=MAX_ITERATIONS,
    ).to_dict()


def verdict(station: str, output: dict[str, Any] | None, error: str | None, facts: dict[str, bool]) -> dict[str, Any]:
    """The agent's typed outcome, or the house rule when the agent didn't give a usable one."""
    try:
        if error:
            raise ValueError(error)
        v = json.loads((output or {}).get("final_response") or "")
        if v.get("kind") == "done":
            return {"kind": "done", "summary": str(v.get("summary", ""))[:200], "source": "agent"}
        if v.get("kind") == "blocked" and v.get("cls") in CLASSES:
            needs = [[c for c in t if c in CONDITIONS] for t in v.get("needs") or []]
            # Discharge: a station never waits on what it controls itself (that's a wait on itself).
            needs = dnf.discharge(needs, {c for c, k in CONDITIONS.items() if k.controller == station})
            if needs and all(needs) and not dnf.satisfied(needs, facts):
                return {"kind": "blocked", "cls": v["cls"], "needs": needs, "note": str(v.get("note", ""))[:200], "source": "agent"}
        # Blocking on what is already true would wake at once and ask again: a spin, not a stop.
        raise ValueError(f"unusable outcome: {v}")
    except (ValueError, TypeError, AttributeError) as e:
        return {**house_rule(station, facts), "source": f"house rule ({str(e)[:80]})"}


def house_rule(station: str, facts: dict[str, bool]) -> dict[str, Any]:
    """What a careful cook does if the agent fails: never guess on allergies or spend."""
    if station == "decorator" and not facts.get("nut_policy_known"):
        return {"kind": "blocked", "cls": "ambiguity", "needs": [["nut_policy_known"]],
                "note": "\"No nuts\" on an almond nougatine base: allergy or preference?"}
    if station == "pantry" and not facts.get("gold_leaf_approved"):
        return {"kind": "blocked", "cls": "authority", "needs": [["gold_leaf_approved"]],
                "note": "Gold leaf is over the ingredient budget; needs the chef's approval."}
    return {"kind": "done", "summary": "Proceeding."}
