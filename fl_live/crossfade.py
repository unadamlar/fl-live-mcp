"""Recognize one existing FL 26 automatic crossfade and verify its removal."""

import math
import struct
from dataclasses import dataclass

from .files_flp import _clip_kind
from .playlist_records import records, selected_arrangement


@dataclass(frozen=True)
class FadeRemoval:
    target: int
    neighbour: int
    milliseconds: float
    # Expected surviving record, including gain, source window and opposite fade.
    survivor: bytes


def _fade(raw, offset):
    return struct.unpack_from("<f", raw, offset)[0]


def plan(image, row, active):
    if not image.project.fl_version.startswith("26.2.1.") or image.project.tempo <= 0:
        raise ValueError("This crossfade check requires FL 26.2.1 and a known tempo")
    lane = [r for r in active if r["track"] == row["track"]]
    if len(lane) != 2 or any(
        r["group"] or _clip_kind(image, r["pattern"], r["channel"]) != "audio"
        for r in lane
    ):
        raise ValueError("Choose a lane containing exactly two ungrouped Audio Clips")
    left, right = sorted(lane, key=lambda r: r["tick"])
    boundary = left["tick"] + left["length"]
    if not left["tick"] < right["tick"] < boundary < right["tick"] + right["length"]:
        raise ValueError("The pair needs a single partial overlap")
    expected = (boundary - right["tick"]) * 60000 / (image.ppq * image.project.tempo)
    active_id = selected_arrangement(image)
    clips = records(image)
    for clip, offset in ((left, 44), (right, 36)):
        raw = clips[active_id, clip["clip_id"]].raw
        if len(raw) != 88 or not math.isclose(
            _fade(raw, offset), expected, abs_tol=0.001, rel_tol=1e-7
        ):
            raise ValueError(
                "Existing fade lengths do not match the overlap at this tempo"
            )
        if clip["clip_id"] != row["clip_id"]:
            neighbour = clip["clip_id"]
            survivor = raw[:offset] + bytes(4) + raw[offset + 4 :]
    return FadeRemoval(row["clip_id"], neighbour, expected, survivor)


def verify(plan, after, delta):
    active = delta["selected_before"]
    if (
        delta["selected_after"] != active
        or delta["source_data_changed"]
        or delta["reordered_stacks"]
        or len(delta["changes"]) != 2
    ):
        return False
    expected = {("delete", active, plan.target), ("modify", active, plan.neighbour)}
    actual = {
        (c["action"], c["before"]["arrangement"], c["before"]["clip_id"])
        for c in delta["changes"]
        if c["before"]
    }
    return (
        actual == expected
        and records(after)[active, plan.neighbour].raw == plan.survivor
    )
