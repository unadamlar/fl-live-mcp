"""Plan toggles for a repeated source hidden underneath other Playlist clips."""
import itertools


def isolate(selected, wanted, candidates):
    """Solve selection parity over visible hit sets. Exclude the target throughout."""
    # A click through a covering clip may select it as it deselects a sibling.
    # A second click on the exposed cover can then deselect just the cover.
    basis = {}
    for index, (_, hits) in enumerate(candidates):
        if wanted in hits:
            continue
        vector = set(hits)
        route = {index}
        while vector:
            pivot = min(vector)
            if pivot not in basis:
                basis[pivot] = vector, route
                break
            existing, steps = basis[pivot]
            vector ^= existing
            route ^= steps
    goal = set(selected) - {wanted}
    route = set()
    while goal:
        pivot = min(goal)
        if pivot not in basis:
            return []
        existing, steps = basis[pivot]
        goal ^= existing
        route ^= steps
    return [candidates[i] for i in sorted(route)]


def intervals(rows, left, right, wanted):
    """Widest visible span for each distinct non-grouped hit set."""
    bounds = {left, right}
    for r in rows:
        for tick in (r["tick"], r["tick"] + r["length"]):
            if left < tick < right:
                bounds.add(tick)
    bounds = sorted(bounds)
    spans = {}
    for lo, hi in itertools.pairwise(bounds):
        at = [r for r in rows if r["tick"] <= lo < r["tick"] + r["length"]]
        ids = frozenset(r["clip_id"] for r in at)
        if not ids or wanted in ids or any(r["group"] for r in at):
            continue
        if ids not in spans or hi - lo > spans[ids][1] - spans[ids][0]:
            spans[ids] = lo, hi
    return spans
