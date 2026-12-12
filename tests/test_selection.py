from fl_live.selection import intervals, isolate


def test_repeated_covered_source_has_a_two_toggle_solution():
    rows = [
        {"tick": 0, "length": 768, "clip_id": 2, "group": 0},
        {"tick": 96, "length": 384, "clip_id": 7, "group": 0},
    ]
    spans = intervals(rows, 0, 768, 1)
    assert spans[frozenset({2})] == (480, 768)
    plan = isolate({1, 7}, 1, [(p, h) for h, p in spans.items()])
    assert len(plan) == 2
    selected = {1, 7}
    for _, hits in plan:
        selected ^= hits
    assert selected == {1}


def test_no_route_for_indistinguishable_or_grouped_layers():
    assert not isolate({1, 7}, 1, [(0, {1, 7}), (1, {7, 9})])
    rows = [
        {"tick": 0, "length": 768, "clip_id": 2, "group": 1},
        {"tick": 96, "length": 384, "clip_id": 7, "group": 0},
    ]
    assert not intervals(rows, 0, 768, 1)
