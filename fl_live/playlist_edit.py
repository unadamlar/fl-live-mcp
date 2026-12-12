"""Target scoped Playlist gestures and compare FL-written checkpoints."""

import hashlib
import re
import time
from itertools import groupby
from pathlib import Path
from typing import Annotated, Literal

from PIL import ImageOps
from pydantic import Field

from . import crossfade, playlist_undo, selection
from . import windows as win
from .bridge import call
from .files_flp import _clip_kind, read_image
from .playlist_records import compare_images, records, selected_arrangement
from .studio import fl_save_current

Nonnegative = Annotated[int, Field(ge=0)]
Positive = Annotated[int, Field(ge=1)]


def _save(path, token):
    state = call("studio_playlist_hint", {"_project_token": token})
    title = win._native("session").decode().split("\t", 2)[2].strip()
    filename = re.sub(r" - FL Studio 20(?:25|26)$", "", title).replace("\\", "/")
    project_title = call("studio_session")["title"]
    if (
        filename.rsplit("/", 1)[-1].casefold() != path.name.casefold()
        and filename != project_title
    ):
        raise ValueError("The active FL filename differs from the requested checkpoint")
    before = path.stat()
    fl_save_current(state["project_token"])

    def written():
        now = path.stat()
        return (now.st_ino, now.st_mtime_ns, now.st_ctime_ns) != (
            before.st_ino,
            before.st_mtime_ns,
            before.st_ctime_ns,
        ) and win._is_flp(path)

    win._wait_for(written, 15, "FL to write the specified project path")
    image = read_image(str(path))
    call("studio_playlist_hint", {"_project_token": token})
    return image


def _checkpoint(target, token):
    if isinstance(target, Path):
        return _save(target, token)
    return target.read(token)


def _finish(result, before, after, history, token, target):
    if isinstance(target, Path):
        return playlist_undo.attach(result, before, after, history, token, target)
    result = dict(
        result, snapshot_path=str(after.path.resolve()), watch_id=target.watch_id
    )
    return playlist_undo.attach(result, before, after, history, token, None)


def _path(path):
    p = Path(path).expanduser()
    if not p.is_absolute() or p.suffix.lower() != ".flp" or not p.is_file():
        raise ValueError("Supply the absolute path of the open, previously saved .flp")
    return p.resolve(strict=True)


def _revision(image):
    digest = hashlib.sha256()
    digest.update(f"{image.ppq}/{selected_arrangement(image)}".encode())
    for i, meta in image.arrangements.items():
        name = meta.name.encode()
        digest.update(i.to_bytes(4, "little") + len(name).to_bytes(4, "little") + name)
        digest.update(hashlib.sha256(image.playlist_blob(meta)).digest())
    return digest.hexdigest()


def fl_playlist_inspect_and_save(path: str, project_token: str) -> dict:
    """Only on explicit save authorization. Save the current FLP and read active arrangement, clip IDs, selection and stacking order from FL's fresh write. Supply the session token from fl_status."""
    image = _save(_path(path), project_token)
    return {
        "project_token": project_token,
        "revision": _revision(image),
        "active_arrangement": selected_arrangement(image),
        "ppq": image.ppq,
        "arrangements": [
            {"index": i, "name": m.name} for i, m in image.arrangements.items()
        ],
        "clips": [
            dict(r.described(), selected=r.selected) for r in records(image).values()
        ],
    }


class Grid:
    def __init__(self, session):
        self.session = session
        self.width, self.height, self.left, self.right, self.top = map(
            int, session.run("playlist-grid").split()
        )

    def hint(self, action, x, y):
        self.session.run(action, self.width, self.height, x, y)
        return call("studio_playlist_hint")

    @staticmethod
    def lane_name(image, meta, track):
        if track in meta.track_names:
            return image.text(meta.track_names[track])
        return f"Track {track}"

    def lane(self, image, track, y):
        meta = image.arrangements[selected_arrangement(image)]

        expected = self.lane_name(image, meta, track)
        if (
            track not in meta.tracks
            or sum(self.lane_name(image, meta, i) == expected for i in meta.tracks) != 1
        ):
            raise ValueError("Playlist lane name is missing or ambiguous")
        if y is None:
            # The lane names are reported by FL when hovering the header column.
            # Sample only visible rows. This works with unequal track heights.
            for probe in range(self.top + 32, self.height - 9, 12):
                if self.hint("playlist-lane", self.left + 2, probe)["hint"] == expected:
                    candidate = probe + 16
                    if (
                        candidate + 5 < self.height
                        and self.hint("playlist-lane", self.left + 2, candidate + 5)[
                            "hint"
                        ]
                        == expected
                    ):
                        y = candidate
                        break
            if y is None:
                raise ValueError(
                    f"Scroll {expected!r} into view or increase its track height"
                )
        # A point well inside the row avoids borders, the clip menu and resize handles.
        for dy in (-15, 0, 5):
            if self.hint("playlist-lane", self.left + 2, y + dy)["hint"] != expected:
                raise ValueError(
                    f"Choose a body pixel inside {expected!r} in the current Playlist view"
                )

        return y

    def title_y(self, y):
        # Automation points and audio handles live below the title strip.
        # Locate its top using FL's lane hints instead of a fixed row height.
        name = self.hint("playlist-lane", self.left + 2, y)["hint"]
        top = y
        while (
            top - 4 > self.top + 4
            and self.hint("playlist-lane", self.left + 2, top - 4)["hint"] == name
        ):
            top -= 4
        return top + 5

    def ruler(self, x, y):
        state = self.hint("playlist-ruler", x, y)
        parts = state["hint"].split(":")
        if len(parts) != 3 or not all(p.isdecimal() for p in parts) or state["ppq"] % 4:
            raise ValueError("Use the Playlist bar/step/tick time display")
        bar, step, tick = map(int, parts)
        value = (bar - 1) * state["ppb"] + (step - 1) * (state["ppq"] // 4) + tick
        if (
            value < 0
            or call("studio_playlist_hint", {"tick": value})["time_display"]
            != state["hint"]
        ):
            raise ValueError(
                "Could not reconcile this ruler position with FL's tick formatter"
            )
        return value

    def x_for(self, tick, y, *, interior=False):
        lo, hi = self.left + 1, self.right - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            t = self.ruler(mid, y)
            if t == tick:
                return mid
            if t < tick:
                lo = mid + 1
            else:
                hi = mid - 1
        if interior and self.left < lo < self.right:
            return lo
        raise ValueError(
            f"Tick {tick} has no exact visible pixel. Scroll or zoom the Playlist"
        )

    def gesture(self, action, point, end=None):
        self.session.run(
            "playlist-edit", action, self.width, self.height, *point, *(end or point)
        )
        time.sleep(0.2)


def _tool(name):
    call("studio_playlist_tool", {"tool": name})


def _menu_command(session, submenu, command):
    session.run("playlist-menu")
    win._wait_for(lambda: session.count_popups() == 1, 3, "Playlist menu")
    win._navigate_popup_item(session, submenu)
    session.popup_key("right")
    win._wait_for(lambda: session.count_popups() == 2, 3, submenu + " submenu")
    win._navigate_popup_item(session, command, popup_count=2)
    session.popup_key("return", popup_count=2)
    win._wait_for(lambda: session.count_popups() == 0, 3, "Playlist menu to close")


def _same(before, after, rotating=()):
    delta = compare_images(before, after)
    if (
        delta["selected_before"] != delta["selected_after"]
        or delta["changes"]
        or delta["source_data_changed"]
        or any(
            set(stack["before"]) != set(rotating)
            or stack["arrangement"] != delta["selected_before"]
            for stack in delta["reordered_stacks"]
        )
    ):
        raise RuntimeError(
            f"Playlist changed during target checks. Inspect before continuing: {delta}"
        )


def _select_point(grid, point, path, token, before):
    _tool("select")
    grid.gesture("place", point)
    after = _checkpoint(path, token)
    _same(before, after)
    active = selected_arrangement(after)
    return after, [
        r.clip_id
        for r in records(after).values()
        if r.arrangement == active and r.selected
    ]


def _pick_layer(grid, point, before, hits, wanted, path, token):
    image, selected = _select_point(grid, point, path, token, before)
    if set(selected) != set(hits):
        raise ValueError(f"FL selected {selected} at the point, expected stack {hits}")
    _menu_command(grid.session, "Select", "Deselect")
    image = _checkpoint(path, token)
    _same(before, image)
    active = selected_arrangement(image)
    if any(r.selected for r in records(image).values() if r.arrangement == active):
        raise RuntimeError("FL still has selected clips")
    _tool("draw")
    seen = set()
    while True:
        order = tuple(
            r.clip_id
            for r in records(image).values()
            if r.arrangement == active and r.clip_id in hits
        )
        if order[-1] == wanted:
            return image
        if order in seen or len(seen) >= len(hits):
            raise ValueError("FL did not cycle the requested instance to the surface")
        seen.add(order)
        grid.gesture("place", point)
        image = _checkpoint(path, token)
        _same(before, image, rotating=hits)


def _shift_lanes(grid, point, image, clip_id, destination, path, token):
    image, selected = _select_point(grid, point, path, token, image)
    if selected != [clip_id]:
        raise ValueError(
            f"Shift requires exactly one selected instance, FL selected {selected}"
        )
    return _shift_selected(grid, image, clip_id, destination, path, token)


def _shift_selected(grid, image, clip_id, destination, path, token):
    active = selected_arrangement(image)
    row = records(image)[active, clip_id].described()
    step = 1 if destination > row["track"] else -1
    for lane in range(row["track"] + step, destination + step, step):
        # FL moves every clip if the selection is empty. Check each saved selection.
        selected = [
            r.clip_id
            for r in records(image).values()
            if r.arrangement == active and r.selected
        ]
        if selected != [clip_id]:
            raise RuntimeError("The clip selection changed between lane shifts")
        _menu_command(grid.session, "Edit", "Shift down" if step == 1 else "Shift up")
        after = _checkpoint(path, token)
        delta = compare_images(image, after)
        changes = delta["changes"]
        if (
            delta["selected_after"] != active
            or delta["reordered_stacks"]
            or delta["source_data_changed"]
            or len(changes) != 1
            or changes[0]["action"] != "move"
            or any(
                changes[0]["after"][k] != v
                for k, v in {
                    "arrangement": active,
                    "clip_id": clip_id,
                    "tick": row["tick"],
                    "track": lane,
                }.items()
            )
        ):
            return after
        image = after
    return image


def _check_audio_overlap(image, active, row, destinations):
    """FL can recalculate a surviving Audio Clip's fade when its neighbour moves or disappears."""
    if _clip_kind(image, row["pattern"], row["channel"]) != "audio":
        return
    for other in active:
        if (
            other["clip_id"] == row["clip_id"]
            or _clip_kind(image, other["pattern"], other["channel"]) != "audio"
        ):
            continue
        if any(
            other["track"] == track
            and start < other["tick"] + other["length"]
            and other["tick"] < start + row["length"]
            for track, start in destinations
        ):
            raise ValueError(
                f"Editing this audio overlap could change the fade on clip {other['clip_id']}"
            )


def _source_menu_row(menu, kind, name):
    # FL paints category headings across the entire popup. Read the heading,
    # then OCR only labels in its section, excluding the source icon column.
    bands = []
    for color, rows in groupby(range(menu.height), key=lambda y: menu.getpixel((4, y))):
        rows = list(rows)
        bands.append((color, rows[0], rows[-1] + 1))
    matches = []
    for i, (color, top, bottom) in enumerate(bands):
        height = bottom - top
        if not 10 <= height <= 50:
            continue
        band = menu.crop((3, top, menu.width - 3, bottom)).convert("L")
        if band.getextrema()[1] - band.getpixel((1, height // 2)) < 20:
            continue
        band = ImageOps.autocontrast(band)
        heading = " ".join(
            w.text
            for row in win._ocr(band.resize((band.width * 3, height * 3)), 7)
            for w in row
        )
        if heading.casefold() != f"{kind} clip sources":
            continue
        end = next((y for c, y, _ in bands[i + 1 :] if c == color), menu.height - 2)
        left = round(2.4 * height)
        if end <= bottom or left >= menu.width - 3:
            continue
        panel = menu.crop((left, bottom, menu.width - 3, end))
        for row in win._ocr(panel.resize((panel.width * 3, panel.height * 3)), 6):
            if " ".join(w.text for w in row) == name:
                matches.append((bottom + row[0].center_y // 3, color))
    if len(matches) != 1:
        raise ValueError(
            f"Could not identify one {kind} source named {name!r} in the Clip Source menu"
        )
    return matches[0]


def _placement_source(image, pattern, channel):
    if pattern is not None:
        item = call("live_get", {"kind": "pattern", "index": pattern})
        if not item["current"] or item.get("name_truncated"):
            raise ValueError("Choose the requested pattern in FL before placing it")
        name = item["name"]
        if any(
            (image.text(p.name) if p.name is not None else f"Pattern {i}") == name
            for i, p in image.patterns.items()
            if i != pattern
        ):
            raise ValueError("The pattern needs a unique name")
        return "pattern", name
    kind = _clip_kind(image, None, channel)
    if kind not in ("audio", "automation"):
        raise ValueError("Choose an existing audio or automation channel")
    name = image.channels[channel].name
    if (
        not name
        or sum(
            c.name == name and _clip_kind(image, None, i) == kind
            for i, c in image.channels.items()
        )
        != 1
    ):
        raise ValueError("The clip source needs a unique name within its type")
    return kind, name


def _source_header(session, arrangement):
    header = session.capture("playlist-header")
    words = [
        w
        for row in win._ocr(header.resize((header.width * 3, header.height * 3)), 7)
        for w in row
    ]
    labels = [w.text for w in words]
    prefix = ["Playlist", "-", *arrangement.split(), ">"]
    starts = [
        i + len(prefix)
        for i in range(len(words))
        if labels[i : i + len(prefix)] == prefix
    ]
    if len(starts) != 1 or starts[0] >= len(words) or labels[starts[0]] == ">":
        raise ValueError("Could not locate the Clip Source menu in the Playlist header")
    return header, words[starts[0] :]


def _choose_source(session, arrangement, kind, name):
    header, source = _source_header(session, arrangement)
    word = source[0]
    session.point(
        "playlist-source-menu",
        header,
        (word.left + word.width // 2) // 3,
        word.center_y // 3,
    )
    win._wait_for(lambda: session.count_popups() == 1, 3, "the Clip Source menu")
    try:
        menu = session.capture_popup()
        y, heading_color = _source_menu_row(menu, kind, name)
        # FL commits the highlighted menu item. A button message addressed to
        # a different row can still commit the previously highlighted source.
        for _ in range(menu.height // 8 + 1):
            current = session.capture_popup()
            if current.size != menu.size:
                raise RuntimeError("The Clip Source menu changed while reading it")
            if sum(heading_color) - sum(current.getpixel((4, y))) >= 90:
                confirmed_y, _ = _source_menu_row(current, kind, name)
                if abs(confirmed_y - y) > 3 or current.getpixel(
                    (4, confirmed_y)
                ) != current.getpixel((4, y)):
                    raise RuntimeError("The highlighted source row moved")
                break
            session.popup_key("down")
            time.sleep(0.06)
        else:
            raise ValueError(f"Could not highlight the {kind} source {name!r}")
        session.popup_key("return")
        win._wait_for(
            lambda: session.count_popups() == 0, 3, "FL to accept the clip source"
        )
    except Exception:
        if session.count_popups() == 1:
            session.popup_key("escape")
        raise

    _, words = _source_header(session, arrangement)
    caption = " ".join(w.text for w in words)
    if not re.match(re.escape(name) + r"(?:\s+[|>›}\-]|$)", caption):
        raise RuntimeError(f"FL did not confirm {name!r} in the Playlist header")


class _CoveredClip(ValueError):
    pass


def _exclude_other_instances(
    grid, before, image, active, selected, wanted, path, token
):
    arrangement = selected_arrangement(before)
    selected = set(selected)
    if wanted not in selected:
        raise ValueError(f"FL did not select the requested instance {wanted} by source")
    _tool("select")
    for row in active:
        if selected == {wanted}:
            break
        if row["clip_id"] == wanted or row["clip_id"] not in selected or row["group"]:
            continue
        try:
            y = grid.lane(before, row["track"], None)
        except ValueError:
            continue
        lane = [r for r in active if r["track"] == row["track"]]
        low = max(row["tick"], grid.ruler(grid.left + 1, y))
        high = min(row["tick"] + row["length"], grid.ruler(grid.right - 8, y))
        if high <= low:
            continue
        try:
            low, high = _grip_interval(
                low,
                high,
                (
                    (r["tick"], r["tick"] + r["length"])
                    for r in lane
                    if r["group"]
                    or r["clip_id"] not in selected
                    or r["clip_id"] == wanted
                ),
            )
        except _CoveredClip:
            continue
        x = grid.x_for((low + high) // 2, y, interior=True)
        if (
            x - 8 <= grid.left
            or x + 8 >= grid.right
            or grid.ruler(x - 8, y) < low
            or grid.ruler(x + 8, y) >= high
        ):
            continue
        tick = grid.ruler(x, y)
        hits = {
            r["clip_id"] for r in lane if r["tick"] <= tick < r["tick"] + r["length"]
        }
        grid.gesture("toggle", (x, y))
        image = _checkpoint(path, token)
        _same(before, image)
        current = {
            r.clip_id
            for r in records(image).values()
            if r.arrangement == arrangement and r.selected
        }
        if wanted not in current or current - selected or (selected - current) - hits:
            raise ValueError("FL changed the selection outside the expected point")
        selected = current
    if selected != {wanted}:
        candidates = []
        tracks = {r["track"] for r in active if r["clip_id"] in selected - {wanted}}
        for track in sorted(tracks):
            lane = [r for r in active if r["track"] == track]
            if len(lane) > 256:
                continue
            try:
                y = grid.lane(before, track, None)
            except ValueError:
                continue
            left = grid.ruler(grid.left + 1, y)
            right = grid.ruler(grid.right - 8, y)
            for hits, (low, high) in selection.intervals(
                lane, left, right, wanted
            ).items():
                x = grid.x_for((low + high) // 2, y, interior=True)
                if (
                    x - 8 > grid.left
                    and x + 8 < grid.right
                    and grid.ruler(x - 8, y) >= low
                    and grid.ruler(x + 8, y) < high
                ):
                    candidates.append(((x, y), hits))
        for point, hits in selection.isolate(selected, wanted, candidates):
            grid.gesture("toggle", point)
            image = _checkpoint(path, token)
            _same(before, image)
            current = {
                r.clip_id
                for r in records(image).values()
                if r.arrangement == arrangement and r.selected
            }
            if current != selected ^ hits:
                raise ValueError(
                    f"FL selected {sorted(current)} unexpectedly. Inspect the Playlist selection"
                )
            selected = current
    if selected != {wanted}:
        raise ValueError(
            f"Could not isolate clip {wanted}. FL still selects {sorted(selected)}"
        )
    return image


def _edit_covered(grid, before, row, active, action, track, tick, path, token):
    arrangement = selected_arrangement(before)
    clip_id = row["clip_id"]
    # FL selects every instance of the source. Never apply a selection edit
    # until FL's own checkpoint identifies exactly the requested instance.
    kind, name = _placement_source(before, row["pattern"], row["channel"])
    horizontal = action == "move" and tick != row["tick"]
    if horizontal:
        # Draw on an empty lane so the occluding instance cannot intercept
        # the drag. Prefer the actual destination when it is already clear.
        occupied = {r["track"] for r in active}
        candidates = sorted(
            set(before.arrangements[arrangement].tracks) - occupied,
            key=lambda lane: (lane != track, abs(lane - row["track"])),
        )
        visible = {
            grid.hint("playlist-lane", grid.left + 2, probe)["hint"]
            for probe in range(grid.top + 32, grid.height - 9, 12)
        }
        meta = before.arrangements[arrangement]
        for lane in candidates:
            if grid.lane_name(before, meta, lane) not in visible:
                continue
            if any(
                before.track_link(meta, i)
                for i in range(
                    min(lane, row["track"], track), max(lane, row["track"], track) + 1
                )
            ):
                continue
            try:
                y = grid.lane(before, lane, None)
            except ValueError:
                continue
            break
        else:
            raise ValueError(
                "Scroll an empty Playlist lane into view to move the covered clip in time"
            )
        travel = [
            (i, row["tick"])
            for i in range(min(lane, row["track"]), max(lane, row["track"]) + 1)
        ]
        travel += [(i, tick) for i in range(min(lane, track), max(lane, track) + 1)]
        _check_audio_overlap(before, active, row, travel)
        left = grid.ruler(grid.left + 1, y)
        right = grid.ruler(grid.right - 8, y)
        shift = tick - row["tick"]
        low = max(left, left - shift, row["tick"])
        high = min(right, right - shift, row["tick"] + row["length"])
        if high <= low:
            raise ValueError("Scroll or zoom until both clip positions are visible")
        x = grid.x_for((low + high) // 2, y, interior=True)
        head = grid.ruler(x, y)
        if (
            grid.ruler(x - 12, y) <= row["tick"]
            or grid.ruler(x + 8, y) >= row["tick"] + row["length"]
        ):
            raise ValueError("Zoom in on the covered clip")
        end = grid.x_for(tick + head - row["tick"], y)
        grip = grid.title_y(y) if row["channel"] is not None else y
    _choose_source(grid.session, before.arrangements[arrangement].name, kind, name)
    _menu_command(grid.session, "Select", "Select by selected source")
    image = _checkpoint(path, token)
    _same(before, image)
    selected = [
        r.clip_id
        for r in records(image).values()
        if r.arrangement == arrangement and r.selected
    ]
    if selected != [clip_id]:
        image = _exclude_other_instances(
            grid, before, image, active, selected, clip_id, path, token
        )
    if action == "delete":
        _menu_command(grid.session, "Edit", "Delete")
        return _checkpoint(path, token)
    if not horizontal:
        return _shift_selected(grid, image, clip_id, track, path, token)
    image = _shift_selected(grid, image, clip_id, lane, path, token)
    if not _result(
        before, image, "move", arrangement, clip_id, lane, row["tick"], None, path
    )["verified"]:
        return image
    grid.lane(image, lane, y)
    if grid.ruler(x, y) != head or grid.ruler(end, y) != tick + head - row["tick"]:
        raise RuntimeError("The view changed after the lane move. Inspect the Playlist")
    _tool("draw")
    grid.gesture("move", (x, grip), (end, grip))
    image = _checkpoint(path, token)
    if (
        lane != track
        and _result(
            before, image, "move", arrangement, clip_id, lane, tick, None, path
        )["verified"]
    ):
        image = _shift_lanes(grid, (end, grip), image, clip_id, track, path, token)
    return image


def _grip_interval(first, last, obstructions):
    """Choose the widest visible interval free of incompatible layers."""
    gaps = []
    cursor = first
    for start, end in sorted(obstructions):
        if start >= last:
            break
        if start > cursor:
            gaps.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < last:
        gaps.append((cursor, last))
    if not gaps:
        raise _CoveredClip(
            "No visible portion of the clip is clear of incompatible layers"
        )
    return max(gaps, key=lambda gap: gap[1] - gap[0])


def fl_playlist_edit_and_save(
    path: str,
    project_token: str,
    revision: str,
    arrangement: Nonnegative,
    action: Literal["place", "move", "delete"],
    clip_id: Nonnegative | None = None,
    source_y: Nonnegative | None = None,
    track: Positive | None = None,
    tick: Nonnegative | None = None,
    destination_y: Nonnegative | None = None,
    pattern: Positive | None = None,
    channel: Nonnegative | None = None,
    remove_crossfade: bool = False,
) -> dict:
    """Only on explicit edit-and-save authorization. Apply one visible, ungrouped Playlist clip edit in the current FLP. Use revision and arrangement from fl_playlist_inspect_and_save. Visible lane positions are located automatically. Optional Y values are body pixels in fl_playlist_view. Destination track is one-based, tick is zero-based. For place, supply the selected pattern index or the zero-based channel index of an existing Audio Clip or Automation Clip. Audio placement requires no later audio clip on that lane. For an existing matched pair of overlapping Audio Clips, set remove_crossfade=true only when deleting one clip and intentionally clearing the surviving clip’s matching fade. Saves include pending user edits, layer selection and final readback."""
    return _edit(
        path,
        project_token,
        revision,
        arrangement,
        action,
        clip_id,
        source_y,
        track,
        tick,
        destination_y,
        pattern,
        channel,
        remove_crossfade,
    )


def _edit(
    path,
    project_token: str,
    revision: str,
    arrangement: Nonnegative,
    action: Literal["place", "move", "delete"],
    clip_id: Nonnegative | None = None,
    source_y: Nonnegative | None = None,
    track: Positive | None = None,
    tick: Nonnegative | None = None,
    destination_y: Nonnegative | None = None,
    pattern: Positive | None = None,
    channel: Nonnegative | None = None,
    remove_crossfade: bool = False,
) -> dict:
    if remove_crossfade and action != "delete":
        raise ValueError(
            "remove_crossfade requires deletion of one existing Audio Clip"
        )
    fade = None
    moving = action == "move"
    placing = action == "place"
    has_dest = action != "delete"
    if (
        (clip_id is None) != placing
        or (placing and source_y is not None)
        or (not has_dest and destination_y is not None)
        or sum(v is not None for v in (pattern, channel)) != int(placing)
        or any((v is not None) != has_dest for v in (tick, track))
    ):
        raise ValueError(
            "Supply clip_id for move/delete, one of pattern or channel for place, and track/tick for place/move"
        )
    if isinstance(path, str):
        path = _path(path)
    before = _checkpoint(path, project_token)
    if _revision(before) != revision or selected_arrangement(before) != arrangement:
        raise ValueError(
            "Stale Playlist revision or active arrangement. Inspect a fresh checkpoint"
        )
    if has_dest and track not in before.arrangements[arrangement].tracks:
        raise ValueError("The destination track does not exist in this arrangement")
    history = call("studio_playlist_history")
    session = win._WindowSession.connect()
    grid = Grid(session)
    active = [
        r.described() for r in records(before).values() if r.arrangement == arrangement
    ]
    source = end = None
    offset = 0
    if not placing:
        row = next((r for r in active if r["clip_id"] == clip_id), None)
        if (
            not row
            or row["group"]
            or _clip_kind(before, row["pattern"], row["channel"])
            not in ("pattern", "audio", "automation")
        ):
            raise ValueError("Choose an ungrouped clip in the active arrangement")
        if moving and (row["track"], row["tick"]) == (track, tick):
            raise ValueError("Clip already occupies the destination")
        positions = [(row["track"], row["tick"])]
        if moving:
            positions += [(row["track"], tick), (track, tick)]
            positions += [
                (lane, tick)
                for lane in range(
                    min(row["track"], track), max(row["track"], track) + 1
                )
            ]
        if remove_crossfade:
            fade = crossfade.plan(before, row, active)
        else:
            _check_audio_overlap(before, active, row, positions)
        source_y = grid.lane(before, row["track"], source_y)
        first = max(row["tick"], grid.ruler(grid.left + 1, source_y))
        last = min(row["tick"] + row["length"], grid.ruler(grid.right - 8, source_y))
        if last <= first:
            raise ValueError("The clip is outside the visible timeline")
        kind = _clip_kind(before, row["pattern"], row["channel"])
        try:
            first, last = _grip_interval(
                first,
                last,
                (
                    (r["tick"], r["tick"] + r["length"])
                    for r in active
                    if r["track"] == row["track"]
                    and (
                        r["group"]
                        or (r["tick"], r["length"]) != (row["tick"], row["length"])
                        or _clip_kind(before, r["pattern"], r["channel"]) != kind
                    )
                ),
            )
        except _CoveredClip:
            if fade:
                raise ValueError(
                    "Scroll the exposed end of the Audio Clip into view"
                ) from None
            if moving:
                grid.lane(before, track, destination_y)
            after = _edit_covered(
                grid, before, row, active, action, track, tick, path, project_token
            )
            result = _result(
                before, after, action, arrangement, clip_id, track, tick, None, path
            )
            return _finish(result, before, after, history, project_token, path)
        head = (first + last) // 2
        grip_y = grid.title_y(source_y) if row["channel"] is not None else source_y
        source = (grid.x_for(head, source_y, interior=True), grip_y)
        head = grid.ruler(*source)
        offset = head - row["tick"]
        if not 0 < offset < row["length"]:
            raise ValueError("The clip body is outside the visible grid")
        if (
            grid.ruler(source[0] - 12, source_y) < first
            or grid.ruler(source[0] + 8, source_y) >= last
        ):
            raise ValueError(
                "Zoom in until the clip has a visible body clear of its edges"
            )
        hits = [
            r
            for r in active
            if r["track"] == row["track"]
            and r["tick"] <= head < r["tick"] + r["length"]
        ]
        if any(
            _clip_kind(before, r["pattern"], r["channel"])
            != _clip_kind(before, row["pattern"], row["channel"])
            or r["group"]
            or (r["tick"], r["length"]) != (row["tick"], row["length"])
            for r in hits
        ):
            raise ValueError(
                "This point contains a grouped, mixed-type or partially overlapping stack"
            )
    if has_dest:
        destination_y = grid.lane(before, track, destination_y)
        end = (grid.x_for(tick + offset, destination_y), destination_y)
    split_move = moving and tick != row["tick"] and track != row["track"]
    if split_move and any(
        r["clip_id"] != clip_id
        and r["track"] == row["track"]
        and r["tick"] <= tick + offset < r["tick"] + r["length"]
        for r in active
    ):
        raise ValueError(
            "The horizontal move would end inside another clip on the source lane"
        )
    if action == "delete" and len(hits) == 1:
        _, selected = _select_point(grid, source, path, project_token, before)
        if selected != [clip_id]:
            raise ValueError(f"FL selected {selected}; expected only clip {clip_id}")
        _menu_command(grid.session, "Edit", "Delete")
        after = _checkpoint(path, project_token)
        result = _result(
            before, after, action, arrangement, clip_id, None, None, None, path
        )
        if fade:
            result["verified"] = crossfade.verify(fade, after, result)
            result["crossfade"] = {
                "neighbour": fade.neighbour,
                "expected_removed_ms": fade.milliseconds,
            }
        return _finish(result, before, after, history, project_token, path)
    if moving and tick == row["tick"] and len(hits) == 1:
        after = _shift_lanes(grid, source, before, clip_id, track, path, project_token)
        result = _result(
            before, after, action, arrangement, clip_id, track, tick, pattern, path
        )
        return _finish(result, before, after, history, project_token, path)
    if placing:
        if any(
            r["track"] == track and r["tick"] <= tick < r["tick"] + r["length"]
            for r in active
        ):
            raise ValueError("The placement point already contains a clip")
        kind, name = _placement_source(before, pattern, channel)
        # FL can change the next audio clip's fade if the new clip reaches it.
        # Its full drawn length is only authoritative after FL creates the instance.
        if kind == "audio" and any(
            r["track"] == track
            and r["tick"] > tick
            and _clip_kind(before, r["pattern"], r["channel"]) == "audio"
            for r in active
        ):
            raise ValueError(
                "Choose an audio placement with no later audio clip on this lane to avoid an automatic crossfade"
            )
        _, selected = _select_point(grid, end, path, project_token, before)
        if selected:
            raise ValueError("FL found clips at the placement point")
        _tool("draw")
        _choose_source(session, before.arrangements[arrangement].name, kind, name)
        source = end
    else:
        _pick_layer(
            grid,
            source,
            before,
            [r["clip_id"] for r in hits],
            clip_id,
            path,
            project_token,
        )
        # Mouse hit-testing near a cut edge or menu can select a different editing command.
        for dx in (-8, 0, 8):
            hint = grid.hint("playlist-hover", source[0] + dx, source[1])["hint"]
            if not re.fullmatch(r"[0-9:]+ for [0-9:]+", hint):
                raise ValueError("The clip body is too narrow or obscured. Zoom in")
    # Repeat coordinate checks after menus/selection, before sending the only structural gesture.
    if has_dest:
        grid.lane(before, track, destination_y)
        if grid.ruler(*end) != tick + offset:
            raise RuntimeError("Playlist view changed during preflight")
    if not placing:
        grid.lane(before, row["track"], source_y)
        if grid.ruler(*source) != head:
            raise RuntimeError("Source moved on screen during preflight")
    try:
        grid.gesture(action, source, (end[0], source[1]) if split_move else end)
        after = _checkpoint(path, project_token)
    except Exception as exc:
        raise RuntimeError(
            f"The gesture may have applied. Inspect the project before retrying. {exc}"
        ) from exc
    if moving and track != row["track"]:
        # FL can stop a drag between its source and requested lane. Only finish
        # a measured, isolated move of this ID that already reached its exact tick.
        current = records(after).get((arrangement, clip_id))
        if current:
            lane = current.described()["track"]
            exact = _result(
                before, after, "move", arrangement, clip_id, lane, tick, None, path
            )
            if lane != track and exact["verified"]:
                y = grid.lane(after, lane, None)
                after = _shift_lanes(
                    grid, (end[0], y), after, clip_id, track, path, project_token
                )
    result = _result(
        before, after, action, arrangement, clip_id, track, tick, pattern, path, channel
    )
    return _finish(result, before, after, history, project_token, path)


def _result(
    before,
    after,
    action,
    arrangement,
    clip_id,
    track,
    tick,
    pattern,
    path,
    channel=None,
):
    delta = compare_images(before, after)
    placing = action == "place"
    has_dest = action != "delete"
    changes = delta["changes"]
    ok = (
        delta["selected_after"] == arrangement
        and not delta["reordered_stacks"]
        and not delta["source_data_changed"]
        and len(changes) == 1
        and changes[0]["action"] == action
    )
    if ok:
        observed = changes[0]["before" if action == "delete" else "after"]
        ok = observed["arrangement"] == arrangement and (
            placing or observed["clip_id"] == clip_id
        )
        if has_dest:
            ok = ok and observed["track"] == track and observed["tick"] == tick
        if placing:
            ok = (
                ok
                and observed["pattern"] == pattern
                and observed["channel"] == channel
                and observed["length"] > 0
            )
    return {
        "verified": ok,
        **({"saved_path": str(path)} if isinstance(path, Path) else {}),
        "revision": _revision(after),
        **delta,
    }
