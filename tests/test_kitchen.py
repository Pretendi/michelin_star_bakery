"""Our own logic, offline: the DNF algebra, verdict validation, and the world graph's wake and idempotency.

No Diagrid, no model, no network. The world graph runs against a temporary .rl file.
"""

import json

import pytest

from bakery import crew, dnf


# ---------------------------------------------------------------- dnf


def test_minimize_drops_duplicates_and_supersets():
    assert dnf.minimize([["a", "b"], ["a"], ["a"], ["c"]]) == [["a"], ["c"]]


def test_product_and_union():
    assert dnf.product([["a"], ["b"]], [["c"]]) == [["a", "c"], ["b", "c"]]
    assert dnf.union([["a", "b"]], [["a"]]) == [["a"]]


def test_discharge_removes_own_authority():
    # the oven waited on oven_free, which it controls itself: discharged, it can proceed
    assert dnf.discharge([["oven_free"]], {"oven_free"}) == [[]]
    assert dnf.discharge([["oven_free", "eggs"]], {"oven_free"}) == [["eggs"]]


def test_satisfied_and_cheapest():
    assert dnf.satisfied([["a", "b"], ["c"]], {"c": True})
    assert not dnf.satisfied([["a", "b"]], {"a": True})
    assert dnf.cheapest([["a", "b"], ["c"]], {"a": 1, "b": 1, "c": 5}) == ["a", "b"]


# ---------------------------------------------------------------- verdict validation


def out(v: dict) -> dict:
    return {"final_response": json.dumps(v)}


def test_valid_block_from_the_agent_is_kept():
    v = crew.verdict("pantry", out({"kind": "blocked", "cls": "authority", "needs": [["gold_leaf_approved"]], "note": "over budget"}), None, {})
    assert (v["kind"], v["cls"], v["needs"], v["source"]) == ("blocked", "authority", [["gold_leaf_approved"]], "agent")


def test_unknown_class_falls_back_to_the_house_rule():
    v = crew.verdict("pantry", out({"kind": "blocked", "cls": "vibes", "needs": [["gold_leaf_approved"]], "note": ""}), None, {})
    assert v["source"].startswith("house rule") and v["cls"] == "authority"


def test_unknown_condition_is_rejected():
    v = crew.verdict("decorator", out({"kind": "blocked", "cls": "ambiguity", "needs": [["a_made_up_flag"]], "note": ""}), None, {})
    assert v["source"].startswith("house rule") and v["needs"] == [["nut_policy_known"]]


def test_anti_spin_rejects_blocking_on_what_is_already_true():
    facts = {"couple_replied": True, "nut_policy_known": True}
    v = crew.verdict("decorator", out({"kind": "blocked", "cls": "authority", "needs": [["couple_replied"]], "note": ""}), None, facts)
    assert v["kind"] == "done" and v["source"].startswith("house rule")


def test_discharge_stops_a_station_waiting_on_itself():
    v = crew.verdict("oven", out({"kind": "blocked", "cls": "ambiguity", "needs": [["oven_free"]], "note": ""}), None, {})
    assert v["kind"] == "done"


def test_llm_error_never_guesses():
    v = crew.verdict("decorator", None, "model unavailable", {})
    assert v["kind"] == "blocked" and v["needs"] == [["nut_policy_known"]]


# ---------------------------------------------------------------- the world graph (offline)


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    import importlib
    import os

    d = tmp_path_factory.mktemp("kitchen")
    os.environ["WORLD_PATH"] = str(d / "kitchen.rl")
    os.environ["SNAPSHOT_PATH"] = str(d / "graph.json")
    os.environ["KITCHEN_PERSIST"] = "0"
    from bakery import world as w

    w = importlib.reload(w)
    w.start()
    w.seed("bake-test", "Wedding croquembouche for 80", 80)
    return w


def test_wake_returns_exactly_the_waiting_station(world):
    world.check("creme", "wf-creme", "bake-test")
    world.suspend("creme", "wf-creme", "depletion", [["eggs_in_stock"]], "waiting on eggs")
    world.check("front_of_house", "wf-foh", "bake-test")
    world.suspend("front_of_house", "wf-foh", "ambiguity", [["couple_replied"]], "waiting on the couple")
    res = world.world_event({"type": "eggs"}, "bake-test")
    assert res["wake"] == ["wf-creme"]


def test_no_lost_wake_up_when_the_condition_is_already_true(world):
    world.world_event({"type": "approve"}, "bake-test")
    r = world.suspend("pantry", "wf-pantry", "authority", [["gold_leaf_approved"]], "late suspension")
    assert r["satisfied"] is True


def test_a_step_done_twice_makes_one_batch(world):
    for _ in range(2):
        world.step_started("choux_piper", "piped:1")
        world.step_done("choux_piper", "piped:1")
    snap = json.loads(open(world.SNAPSHOT_PATH).read())
    batches = [n for n in snap["nodes"] if "Batch" in n["labels"] and n["props"]["kind"] == "piped"]
    step = next(n["props"] for n in snap["nodes"] if "Step" in n["labels"] and n["props"]["id"] == "choux_piper:piped:1")
    assert len(batches) == 1
    assert step["starts_after_done"] == 1  # verify would report this as completed work redone


def test_stale_run_is_refused(world):
    assert world.check("oven", "wf-old", "bake-old")["stale"] is True
    assert world.world_event({"type": "thermometer"}, "bake-old")["stale"] is True
