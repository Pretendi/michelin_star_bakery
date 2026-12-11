"""Suspension statements as monotone DNF: an OR of AND-terms of condition names.

`[["car"], ["walk_time", "dry_weather"]]` reads "a car, or (walking time and dry
weather)". Each term is a minimal set of conditions that would let a task proceed.
Pure functions, no I/O: safe to call from workflow code.
"""

DNF = list[list[str]]


def minimize(d: DNF) -> DNF:
    """Drop duplicate terms and any term that contains another (absorption)."""
    terms = {frozenset(t) for t in d}
    keep = [t for t in terms if not any(o < t for o in terms)]
    return sorted((sorted(t) for t in keep), key=lambda t: (len(t), t))


def product(a: DNF, b: DNF) -> DNF:
    """Blocked by both (AND of children): every pairing of their terms."""
    return minimize([[*x, *y] for x in a for y in b])


def union(a: DNF, b: DNF) -> DNF:
    """Blocked by either alternative (OR of children)."""
    return minimize([*a, *b])


def discharge(d: DNF, authority: set[str]) -> DNF:
    """Remove the conditions a parent can establish itself. An empty term
    means the parent can unblock this on its own."""
    return minimize([[c for c in t if c not in authority] for t in d])


def satisfied(d: DNF, facts: dict[str, bool]) -> bool:
    return any(all(facts.get(c, False) for c in t) for t in d)


def cheapest(d: DNF, cost: dict[str, float]) -> list[str]:
    """The term to ask for: minimum total cost of its conditions."""
    return min(d, key=lambda t: sum(cost.get(c, 1.0) for c in t)) if d else []
