"""Move or remove a complete FL Playlist clip group."""

from pathlib import Path
from typing import Literal

from . import playlist_edit as edit
from .bridge import call
from .playlist_records import compare_images, records, selected_arrangement


def _check(before, after, ids, action, lanes, ticks):
    delta = compare_images(before, after)
    valid = (
        not delta["source_data_changed"]
        and not delta["reordered_stacks"]
        and delta["selected_before"] == delta["selected_after"]
        and len(delta["changes"]) == len(ids)
    )
    seen = set()
    for change in delta["changes"]:
        src = change["before"]
        if (
            not src
            or change["action"] != action
            or src["arrangement"] != delta["selected_before"]
        ):
            valid = False
            continue
        seen.add(src["clip_id"])
        if action == "move":
            dst = change["after"]
            valid = (
                valid
                and dst["track"] - src["track"] == lanes
                and dst["tick"] - src["tick"] == ticks
            )
    return dict(verified=valid and seen == ids, **delta)


def fl_playlist_edit_group_and_save(
    path: str,
    project_token: str,
    revision: str,
    arrangement: edit.Nonnegative,
    group: edit.Positive,
    clip_id: edit.Nonnegative,
    action: Literal["move", "delete"],
    track: edit.Positive | None = None,
    tick: edit.Nonnegative | None = None,
) -> dict:
    """With explicit save permission, move or delete an entire clip group. Supply the group and a visible member ID. Destination coordinates refer to that member; every other member keeps its relative offset."""
    return _group(
        path, project_token, revision, arrangement, group, clip_id, action, track, tick
    )


def _group(
    path, project_token, revision, arrangement, group, clip_id, action, track, tick
):
    moving = action == "move"
    if (track is not None) != moving or (tick is not None) != moving:
        raise ValueError("Supply both destination track and tick for a group move")
    if isinstance(path, str):
        path = edit._path(path)
    before = edit._checkpoint(path, project_token)
    if (
        selected_arrangement(before) != arrangement
        or edit._revision(before) != revision
    ):
        raise ValueError("Stale Playlist revision or arrangement")
    members = {
        r.clip_id: r.described()
        for r in records(before).values()
        if r.arrangement == arrangement and r.described()["group"] == group
    }
    if clip_id not in members:
        raise ValueError("The chosen instance is outside this group")
    anchor = members[clip_id]
    lanes = track - anchor["track"] if moving else 0
    ticks = tick - anchor["tick"] if moving else 0
    if moving and not (lanes or ticks):
        raise ValueError("The group already occupies this destination")
    tracks = before.arrangements[arrangement].tracks
    if any(
        r["tick"] + ticks < 0 or r["track"] + lanes not in tracks
        for r in members.values()
    ):
        raise ValueError("A group member would leave the arrangement")
    neighbours = [
        record.described()
        for record in records(before).values()
        if record.arrangement == arrangement and record.clip_id not in members
    ]
    step = 1 if lanes > 0 else -1
    for member in members.values():
        positions = [(member["track"], member["tick"])]
        positions.extend(
            (member["track"] + offset, member["tick"] + ticks)
            for offset in range(0, lanes + step, step)
        )
        edit._check_audio_overlap(before, neighbours, member, positions)
    history = call("studio_playlist_history")
    grid = edit.Grid(edit.win._WindowSession.connect())
    y = grid.lane(before, anchor["track"], None)
    low = max(anchor["tick"], grid.ruler(grid.left + 1, y))
    high = min(anchor["tick"] + anchor["length"], grid.ruler(grid.right - 8, y))
    if high <= low:
        raise ValueError("Scroll the chosen group member into view")
    x = grid.x_for((low + high) // 2, y, interior=True)
    if (
        grid.ruler(x - 12, y) < anchor["tick"]
        or grid.ruler(x + 8, y) >= anchor["tick"] + anchor["length"]
    ):
        raise ValueError("Zoom in on the group member")
    grip = grid.title_y(y) if anchor["channel"] is not None else y
    dest = grid.x_for(grid.ruler(x, y) + ticks, y) if ticks else x
    ids = set(members)
    image, selected = edit._select_point(grid, (x, grip), path, project_token, before)
    if set(selected) != ids:
        raise ValueError(
            "FL did not select precisely the requested group. Choose another visible member."
        )
    if not moving:
        edit._menu_command(grid.session, "Edit", "Delete")
        image = edit._checkpoint(path, project_token)
    elif ticks:
        edit._tool("draw")
        grid.gesture("move", (x, grip), (dest, grip))
        image = edit._checkpoint(path, project_token)
    for done in range(0, lanes, step):
        if (ticks or done) and not _check(before, image, ids, "move", done, ticks)[
            "verified"
        ]:
            break
        if {
            r.clip_id
            for r in records(image).values()
            if r.arrangement == arrangement and r.selected
        } != ids:
            break
        edit._menu_command(
            grid.session, "Edit", "Shift down" if step == 1 else "Shift up"
        )
        image = edit._checkpoint(path, project_token)
    result = dict(
        _check(before, image, ids, action, lanes, ticks),
        revision=edit._revision(image),
        **({"saved_path": str(path)} if isinstance(path, Path) else {}),
    )
    return edit._finish(result, before, image, history, project_token, path)
