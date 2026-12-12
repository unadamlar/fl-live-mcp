"""Instance-level comparisons of Playlist records from one FL session."""

import struct
from collections import defaultdict
from dataclasses import dataclass, field

from flpkit.detect import PATTERN_INDEX_BASE, PLAYLIST_TRACK_SPACE, playlist_stride

from .files_flp import PLACEABLE_STRIDES, read_image


@dataclass(frozen=True)
class Instance:
    arrangement: int
    clip_id: int
    raw: bytes
    selected: bool = field(compare=False)

    def described(self):
        tick, base, source, length, lane, group = struct.unpack_from(
            "<IHHIHH", self.raw
        )
        return {
            "arrangement": self.arrangement,
            "clip_id": self.clip_id,
            "track": PLAYLIST_TRACK_SPACE - lane,
            "tick": tick,
            "length": length,
            "group": group,
            "pattern": source - base if source > base else None,
            "channel": source if source <= base else None,
            "window_raw": self.raw[24:32].hex(),
        }


def selected_arrangement(image):
    values = [
        int.from_bytes(image.payload(i), "little")
        for i, (tag, _, _) in enumerate(image.events)
        if tag == 100
    ]
    if len(values) == 1 and values[0] in image.arrangements:
        return values[0]
    if not values and len(image.arrangements) == 1:
        return next(iter(image.arrangements))
    raise ValueError("Missing or ambiguous selected arrangement in this FLP")


def records(image):
    result = {}
    for arrangement, meta in image.arrangements.items():
        blob = image.playlist_blob(meta)
        if not blob:
            continue
        stride = playlist_stride(blob)
        if stride not in PLACEABLE_STRIDES:
            raise ValueError("Unsupported Playlist instance record size")
        for pos in range(0, len(blob), stride):
            raw = blob[pos : pos + stride]
            if struct.unpack_from("<H", raw, 4)[0] != PATTERN_INDEX_BASE:
                raise ValueError("Unsupported Playlist source encoding")
            clip_id = struct.unpack_from("<I", raw, 32)[0]
            key = arrangement, clip_id
            if key in result:
                raise ValueError(f"Duplicate clip ID in arrangement {arrangement}")
            # FL changes the selection independently of structural edits.
            normalized = bytearray(raw)
            normalized[19] &= 0x3F
            result[key] = Instance(
                arrangement, clip_id, bytes(normalized), bool(raw[19] & 0x80)
            )
    return result


def playlist_inventory(path: str) -> dict:
    """Read arrangement-qualified clip IDs and ticks from an FL-written project snapshot. IDs are session-local and can be reassigned on reopen."""
    image = read_image(path)
    return {
        "selected_arrangement": selected_arrangement(image),
        "ppq": image.ppq,
        "arrangements": {i: m.name for i, m in image.arrangements.items()},
        "clips": [v.described() for v in records(image).values()],
    }


def compare_playlist_files(before: str, after: str) -> dict:
    """Compare two FL-written snapshots from the same open session. Report every changed clip in every arrangement, including coincident instances."""
    first, last = read_image(before), read_image(after)
    return compare_images(first, last)


def _sources(image):
    return (
        {
            i: image.payload(m.notes)
            for i, m in image.patterns.items()
            if m.notes is not None
        },
        {i: image.payload(e) for i, e in image.sample_events.items()},
        {i: c.automation for i, c in image.channels.items() if c.is_automation},
    )


def _stack_order(rows, common):
    stacks = defaultdict(list)
    for key, row in rows.items():
        if key in common:
            clip = row.described()
            stacks[row.arrangement, clip["track"], clip["tick"], clip["length"]].append(
                row.clip_id
            )
    return stacks


def compare_images(first, last):
    if first.ppq != last.ppq or first.project.fl_version != last.project.fl_version:
        raise ValueError("Project resolution or FL version differs")
    if {i: m.name for i, m in first.arrangements.items()} != {
        i: m.name for i, m in last.arrangements.items()
    }:
        raise ValueError("Arrangement lists differ")
    old, new = records(first), records(last)
    changes = []
    for key in sorted(old.keys() | new.keys()):
        a, b = old.get(key), new.get(key)
        if a == b:
            continue
        if a is None:
            action = "place"
        elif b is None:
            action = "delete"
        elif moved_only(a, b):
            action = "move"
        else:
            action = "modify"
        changes.append(
            {
                "action": action,
                "before": a.described() if a else None,
                "after": b.described() if b else None,
            }
        )
    # Compare relative order only among instances that stayed in the same stack.
    common = {key for key in old.keys() & new.keys() if old[key] == new[key]}
    a, b = _stack_order(old, common), _stack_order(new, common)
    return {
        "source_data_changed": _sources(first) != _sources(last),
        "reordered_stacks": [
            {
                "arrangement": key[0],
                "track": key[1],
                "tick": key[2],
                "length": key[3],
                "before": order,
                "after": b[key],
            }
            for key, order in a.items()
            if order != b[key]
        ],
        "selected_before": selected_arrangement(first),
        "selected_after": selected_arrangement(last),
        "changes": changes,
    }


def moved_only(a, b):
    # FL sets bit 14 on a dragged clip. Preserve and compare every other
    # non-position byte, including the cut window and all fade/gain fields.
    expected = bytearray(a.raw)
    expected[:4] = b.raw[:4]
    expected[12:14] = b.raw[12:14]
    return bytes(expected) == b.raw and (a.raw[:4], a.raw[12:14]) != (
        b.raw[:4],
        b.raw[12:14],
    )
