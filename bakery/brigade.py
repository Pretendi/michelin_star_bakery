"""The brigade as data: conditions, who controls them, and the stations that need them.

Each station is one durable workflow (kitchen.station_workflow). Its `needs` are
checked in the Relate graph before any model call (zero tokens); the first one
that is false names the suspension class. Judgment calls (an ambiguous order,
spending over budget) are left to the station's CrewAI agent, which ends its
turn with report_done or report_blocked (crew.py).
"""

import os
from dataclasses import dataclass

# The 8 classes: which precondition of acting is false?
CLASSES = {
    "contention": "Is it free?",
    "depletion": "Is there any?",
    "fault": "Does it work?",
    "ambiguity": "Do I know?",
    "authority": "May I?",
    "dependency": "Is it time?",
    "revision": "Is it still wanted?",
    "host_failure": "Am I alive?",
}


@dataclass(frozen=True)
class Condition:
    controller: str  # a station id, a person, "timer" or "runtime"
    cls: str  # the suspension class when this is the false precondition
    label: str


CONDITIONS: dict[str, Condition] = {
    "oven_free": Condition("oven", "contention", "Oven free"),
    "eggs_in_stock": Condition("egg supplier", "depletion", "Eggs for the cream"),
    "thermometer_ok": Condition("equipment supplier", "fault", "Candy thermometer works"),
    "couple_replied": Condition("the couple", "ambiguity", "The couple answered"),
    "nut_policy_known": Condition("front_of_house", "ambiguity", "Nut policy known"),
    "gold_leaf_approved": Condition("chef", "authority", "Gold leaf approved"),
    "gold_leaf_in_stock": Condition("pantry", "dependency", "Gold leaf in stock"),
    "puffs_piped": Condition("choux_piper", "dependency", "All puffs piped"),
    "puffs_baked": Condition("oven", "dependency", "All puffs baked"),
    "puffs_cooled": Condition("timer", "dependency", "Puffs cooled"),
    "cream_cooked": Condition("creme", "dependency", "Pastry cream cooked"),
    "cream_chilled": Condition("timer", "dependency", "Cream chilled"),
    "puffs_filled": Condition("filler", "dependency", "All puffs filled"),
    "decor_ready": Condition("decorator", "dependency", "Base and decor ready"),
    "caramel_ready": Condition("caramelier", "dependency", "Caramel ready"),
    "tower_built": Condition("assembler", "dependency", "Tower built"),
    "process_alive": Condition("runtime", "host_failure", "Kitchen process alive"),
}

# Conditions computed from batch counts against the order's target (so a
# revision from 80 to 120 guests makes them false again).
DERIVED = {"puffs_piped": "piped", "puffs_baked": "baked", "puffs_filled": "filled"}

# Elapsed-time conditions: the station waits on a durable timer, then sets them itself.
TIMERS = {
    "puffs_cooled": int(os.environ.get("COOL_SECONDS", "6")),
    "cream_chilled": int(os.environ.get("CHILL_SECONDS", "10")),
}
FAULT_RETRY_SECONDS = int(os.environ.get("FAULT_RETRY_SECONDS", "5"))
STEP_SECONDS = float(os.environ.get("STEP_SECONDS", "1.5"))
BATCH_SIZE = 20
PUFFS_PER_GUEST = 1

PEOPLE = {
    "the couple": "Couple",
    "egg supplier": "Supplier",
    "equipment supplier": "Supplier",
}

INITIAL = {
    "oven_free": False,  # the choux bake has the oven booked first
    "eggs_in_stock": False,  # 12 eggs, 8 allocated to the choux; the cream needs 6
    "thermometer_ok": False,  # stuck at 140°C; caramel needs about 170°C
    "couple_replied": False,
    "nut_policy_known": False,
    "gold_leaf_approved": False,
    "process_alive": True,
}

ORDER_NOTES = "No nuts please! Gold leaf on top. Tower on a classic almond nougatine base."
BUDGET = {"ingredients_left": 60, "gold_leaf_cost": 200}


@dataclass(frozen=True)
class Station:
    id: str
    name: str
    goal: str
    persona: str
    needs: tuple[str, ...] = ()  # AND of preconditions, checked in the graph in order
    task: str = ""  # what the CrewAI turn is asked once the needs hold
    produces: tuple[str, ...] = ()  # conditions set true when done (non-derived)
    batches: str | None = None  # batch kind for per-batch steps ("piped", "baked", "filled")
    steps: tuple[str, ...] = ()
    holds: str | None = None  # a resource held while working
    suspendable: bool = True


STATIONS: dict[str, Station] = {
    s.id: s
    for s in [
        Station(
            "choux_piper", "Choux piper", "Pipe every choux puff the order needs",
            "You pipe choux pastry. Eggs on hand were allocated to you by the chef.",
            task="Plan piping {target} puffs in batches of 20 for {guests} guests.",
            batches="piped",
        ),
        Station(
            "oven", "Oven", "Bake the choux undisturbed and release the oven",
            "You run the oven's bake slots. Opening the door mid-bake deflates the choux.",
            needs=("puffs_piped",),
            task="All {target} puffs are piped. The oven is yours: the choux bake slot is booked to you. Confirm the bake plan.",
            batches="baked", holds="oven", produces=("oven_free",),
        ),
        Station(
            "creme", "Crème pâtissière", "Cook the pastry cream",
            "You cook crème pâtissière. It needs 6 eggs.",
            needs=("eggs_in_stock",),
            task="Eggs are in. Confirm you can cook the pastry cream.",
            steps=("cook cream",), produces=("cream_cooked",),
        ),
        Station(
            "filler", "Filler", "Fill cooled puffs with chilled cream",
            "You fill puffs. Warm puffs or warm cream make the tower slump.",
            needs=("puffs_baked", "cream_cooked", "puffs_cooled", "cream_chilled"),
            task="Puffs are cool and cream is chilled. Confirm filling {target} puffs.",
            batches="filled",
        ),
        Station(
            "pantry", "Pantry", "Buy the gold leaf for the decoration",
            "You buy ingredients. Any purchase over the remaining ingredient budget needs the chef's approval.",
            task=(
                "The order asks for gold leaf. It costs ${gold_leaf_cost}; the ingredient budget left is "
                "${ingredients_left}. Chef's approval for over-budget spend: {gold_leaf_approved}."
            ),
            steps=("order gold leaf",), produces=("gold_leaf_in_stock",),
        ),
        Station(
            "decorator", "Decorator", "Make the base and the spun-sugar decor",
            "You make the tower's base and decorations. The house base is almond nougatine, baked in the oven.",
            needs=("oven_free",),
            task=(
                "Order notes: \"{notes}\". Your recipe: almond nougatine base. "
                "Nut policy from the couple: {nut_policy}. Once the policy is known, adapting the base to it "
                "(e.g. a nut-free sugar base) is within your own authority."
            ),
            steps=("bake base", "spin sugar"), produces=("decor_ready",),
        ),
        Station(
            "front_of_house", "Front of house", "Speak for the couple",
            "You are the couple's proxy. Turn what they say into a clear instruction for the kitchen.",
            needs=("couple_replied",),
            task="The kitchen asked whether \"no nuts\" is an allergy or a preference. The couple replied: \"{couple_reply}\".",
            produces=("nut_policy_known",),
        ),
        Station(
            "caramelier", "Caramelier", "Cook the caramel and glue the tower in one pass",
            "You make caramel. Once it is on the heat it cannot be paused, so you never start unless everything is ready.",
            needs=("thermometer_ok", "puffs_filled"),
            task="Every precondition holds: thermometer working, all {target} puffs filled. Confirm the caramel can start.",
            steps=("cook caramel to 170°C", "glue the tower"), produces=("caramel_ready",),
            suspendable=False,
        ),
        Station(
            "assembler", "Assembler", "Build the tower on the cone",
            "You assemble the croquembouche.",
            needs=("caramel_ready", "decor_ready", "gold_leaf_in_stock"),
            task="Caramel, decor and gold leaf are ready. Confirm assembly of {target} puffs.",
            steps=("build tower", "finish with gold leaf"), produces=("tower_built",),
        ),
    ]
}

CHEF = Station(
    "chef", "Chef de cuisine", "Run the brigade and keep the order on track",
    "You are the expediter at the pass. You approve spending, allocate scarce stock and replan when the order changes.",
    task="The order is a wedding croquembouche for {guests} guests ({target} puffs). {note} State the plan in one sentence.",
)
BATCH_STATIONS = [s.id for s in STATIONS.values() if s.batches]


def target_puffs(guests: int) -> int:
    return guests * PUFFS_PER_GUEST


def batches_for(target: int) -> int:
    return -(-target // BATCH_SIZE)
