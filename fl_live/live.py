"""Bounded tools for the project currently open in FL Studio."""

from __future__ import annotations

import json
import math
import re
import time
from itertools import pairwise
from typing import Annotated, Literal, NotRequired, TypedDict

from pydantic import Field

from .bridge import call

Kind = Literal["mixer", "channel", "playlist", "pattern", "marker"]
EditAction = Literal[
    "mixer_name", "mixer_normalized", "mixer_db", "mixer_pan", "mixer_stereo",
    "mixer_mute", "mixer_solo", "mixer_fx", "mixer_select", "mixer_route",
    "mixer_slot_mix", "channel_name", "channel_normalized", "channel_db",
    "channel_pan", "channel_mute", "channel_solo", "channel_select", "channel_route",
    "playlist_name", "playlist_mute", "pattern_name", "pattern_select",
]
TransportAction = Literal["play", "stop", "mode", "seek", "tempo", "close_windows"]
Scalar = str | int | float | bool


class StepNote(TypedDict, total=False):
    pitch: int
    velocity: int


class Edit(TypedDict):
    action: EditAction
    index: int
    value: NotRequired[Scalar]
    slot: NotRequired[int]
    destination: NotRequired[int]
    level: NotRequired[float]
    allow_linked: NotRequired[bool]


_READ = {"readOnlyHint": True, "idempotentHint": True, "openWorldHint": False}
_WRITE = {"readOnlyHint": False, "idempotentHint": False, "openWorldHint": False}
_LINK_WARNINGS = [
    "Playlist track links can propagate name changes between playlist tracks, channels and mixer inserts.",
    ("Retargeting a channel with a locked insert can move the insert and its effects. "
     "The MIDI scripting API does not expose either type of link."),
    ("Fruity Send destination menus are unavailable through the MIDI scripting API. "
     "Use mixer sends when they suit the routing."),
]


def _page(start: int | None, limit: int, **params) -> dict:
    if start is not None:
        params["start"] = start
    return dict(params, limit=limit)


def _token(project_token: str | None = None) -> str:
    if project_token is not None:
        return project_token
    state = call("live_state", {})
    if state["project_loading"]:
        raise RuntimeError("Wait for FL Studio to finish loading the project.")
    return state["project_token"]


def _write_edit(edit: Edit, token: str) -> dict:
    params = dict(edit, _project_token=token)
    before = call("live_edit", dict(params, apply=True))
    after = call("live_edit", params)
    if not after["matched"]:
        time.sleep(0.06)
        after = call("live_edit", params)
    output = {"action": edit["action"], "index": edit["index"],
              "before": before["value"], "after": after["value"], "verified": after["matched"]}
    if before.get("insert_move_detected"):
        output["insert_move_detected"] = True
        output["warning"] = "One of the mixer insert names changed during routing. Inspect the mixer before continuing."
    return output


def _run_batch(edits: list[Edit], project_token: str | None) -> dict:
    token = _token(project_token)
    for position, edit in enumerate(edits):
        try:
            # Preflight bounds/value combinations across the batch before
            # mutating. The controller repeats these checks on each apply.
            call("live_edit", dict(edit, _project_token=token, preflight=True))
        except (RuntimeError, ValueError, KeyError, TypeError) as exc:
            return {"verified": False, "completed": [], "failed_at": position,
                    "phase": "preflight", "error": str(exc)}
    completed = []
    for position, edit in enumerate(edits):
        try:
            result = _write_edit(edit, token)
        except (RuntimeError, ValueError, KeyError, TypeError) as exc:
            return {"verified": False, "completed": completed, "failed_at": position,
                    "phase": "apply_or_readback", "error": str(exc),
                    "check_current_edit": True}
        if not result["verified"] or result.get("insert_move_detected"):
            return {"verified": False, "completed": completed, "failed_at": position,
                    "phase": "readback", "current": result}
        completed.append(result)
    return {"verified": True, "completed": completed}


def _parameter(index: int, slot: int, parameter: int | str,
               project_token: str | None = None) -> dict:
    address = {"index": index, "slot": slot, "_project_token": _token(project_token)}
    if isinstance(parameter, str):
        if not parameter.strip() or len(json.dumps(parameter)) - 2 > 240:
            raise ValueError("Parameter name is empty or too long.")
        start = 0
        matches = []
        while start is not None:
            data = call("live_params", dict(address, start=start, match=parameter, limit=2))
            matches.extend(item["parameter"] for item in data["items"])
            if len(matches) > 1:
                raise ValueError(f"Parameter name {parameter!r} is ambiguous. Use its index from live_params.")
            start = data["next_start"]
        if not matches:
            raise ValueError(f"No parameter named {parameter!r}. Use live_params to inspect available names.")
        parameter = matches[0]
    return call("live_parameter", dict(address, parameter=parameter))


_DISPLAY = re.compile(r"^([+-]?(?:\d+(?:[.,]\d+)?|[.,]\d+))\s*(.*?)$")
_DB_WITH_GAIN = re.compile(r"^db\s+[+-]?(?:\d+(?:[.,]\d+)?|[.,]\d+)$")
_UNITS = {
    "khz": ("hz", 1000.0), "hz": ("hz", 1.0),
    "s": ("ms", 1000.0), "sec": ("ms", 1000.0), "secs": ("ms", 1000.0),
    "ms": ("ms", 1.0), "µs": ("ms", 0.001), "us": ("ms", 0.001),
    "db": ("db", 1.0), "%": ("%", 1.0), "% wet": ("%", 1.0),
    "% separated": ("% stereo", 1.0), "% merged": ("% stereo", -1.0),
    ":1": ("ratio", 1.0), ": 1": ("ratio", 1.0), "": ("", 1.0),
}


def _label(text: str) -> str:
    return " ".join(text.strip().casefold().replace("−", "-").split())


def _display_value(text: str, default_unit: str | None = None) -> tuple[float, str, float] | None:
    label = _label(text)
    if label in ("original", "centered"):
        if default_unit in ("% stereo", "%"):
            return 0.0, default_unit, 1.0
        return None
    match = _DISPLAY.fullmatch(label)
    if match is None:
        return None
    number, raw_unit = match.groups()
    if _DB_WITH_GAIN.fullmatch(raw_unit):
        raw_unit = "db"
    if raw_unit not in _UNITS and any(char.isdigit() for char in raw_unit):
        return None
    unit, scale = _UNITS.get(raw_unit, (raw_unit, 1.0))
    numeric = float(number.replace(",", ".")) * scale
    return (numeric, unit, scale) if math.isfinite(numeric) else None


def _find_display(probe, before: dict, display: str, tolerance: float | None) -> dict:
    target_label = _label(display)
    target = _display_value(display)

    def match(candidate):
        if _label(candidate["display"]) == target_label:
            return True
        if target is None:
            return False
        value, unit, scale = target
        observed = _display_value(candidate["display"], unit)
        if observed is None or (unit and observed[1] != unit):
            return False
        allowed = tolerance * abs(scale) if tolerance is not None else 1e-8
        return abs(observed[0] - value) <= allowed

    if match(before):
        return before
    if not before["display"]:
        raise ValueError("FL did not expose a display string for this parameter. Use normalized values.")
    if target is None:
        # Enumerations can quantize their normalized values. Test a bounded set
        # of positions, then require exactly the label that the plugin returned.
        for value in (0.0, 1.0, *(i / 32 for i in range(1, 32))):
            candidate = probe(value)
            if match(candidate):
                return candidate
        raise ValueError("FL did not display that label at any probed position. Use a normalized value.")

    value, unit, _ = target

    def observed(candidate):
        converted = _display_value(candidate["display"], unit)
        if converted is None or (unit and converted[1] != unit):
            return None
        return converted

    # Seek a monotonic bracket without assuming that normalized 0 or 1 has a
    # numeric display. Some FL controls label an endpoint Off or Inactive.
    points = []
    for x in (0.0, 1.0, 0.25, 0.5, 0.75, 0.015625, 0.125, 0.875, 0.984375):
        candidate = probe(x)
        if match(candidate):
            return candidate
        number = observed(candidate)
        if number is not None:
            points.append((x, *number[:2]))
    points.sort()
    units = {point[2] for point in points}
    if len(units) != 1:
        raise ValueError("FL displayed incompatible or unsupported units. Include the displayed unit in your target.")
    intervals = [(left, right) for left, right in pairwise(points)
                 if min(left[1], right[1]) < value < max(left[1], right[1])]
    if len(intervals) != 1:
        raise ValueError("The displayed target does not have a unique numeric bracket. "
                         "Use a normalized value or give a tolerance for rounding.")
    (lo, lo_value, _), (hi, hi_value, _) = intervals[0]
    increasing = lo_value < hi_value
    for _ in range(17):
        mid = (lo + hi) / 2
        candidate = probe(mid)
        if match(candidate):
            return candidate
        number = observed(candidate)
        if number is None or number[1] not in units:
            break
        if (number[0] < value) == increasing:
            lo = mid
        else:
            hi = mid
    raise ValueError("No matching displayed value was found. Use an explicit tolerance or a normalized value.")


def _set_parameter(index: int, slot: int, parameter: int | str, normalized: float | None,
                   display: str | None, tolerance: float | None,
                   project_token: str | None, restore_identity: tuple[str,str] | None = None) -> dict:
    if (normalized is None) == (display is None):
        raise ValueError("Provide either normalized or display.")
    if normalized is not None and not 0 <= normalized <= 1:
        raise ValueError("Normalized parameter values must be between 0 and 1.")
    if tolerance is not None and (not math.isfinite(tolerance) or tolerance < 0):
        raise ValueError("Tolerance must be finite and nonnegative.")
    if display is not None and not display.strip():
        raise ValueError("Display target must not be empty.")
    before = _parameter(index, slot, parameter, project_token)
    if restore_identity is not None and (before["plugin"],before["name"]) != restore_identity:
        raise ValueError("Restore plugin or control changed identity")
    if before["normalized"] is None:
        raise ValueError("FL did not provide a usable original parameter value.")
    address = {"index": index, "slot": slot, "parameter": before["parameter"],
               "_project_token": before["project_token"], "expected_plugin": before["plugin"],
               "expected_count": before["total"], "expected_name": before["name"]}
    latest = before
    attempted = False

    def probe(value):
        nonlocal latest, attempted
        attempted = True
        call("live_param_write", dict(address, normalized=value, calibrating=display is not None or restore_identity is not None,
                                     expected_value=latest["normalized"]))
        # FL can return the previous normalized value or display until UI
        # processing resumes. Wait on the host between separate callbacks.
        time.sleep(0.06)
        latest = call("live_parameter", address)
        return latest

    try:
        if display is not None:
            after = _find_display(probe, before, display, tolerance)
        else:
            allowed = 0.00015 if tolerance is None else tolerance
            after = before if abs(before["normalized"] - normalized) <= allowed else probe(normalized)
            if after["normalized"] is None or abs(after["normalized"] - normalized) > allowed:
                raise ValueError(f"FL returned {after['normalized']} for {normalized}. A quantized control may need an explicit tolerance.")
    except (RuntimeError, ValueError, KeyError, TypeError) as exc:
        failed_readback = latest
        restored = None
        if attempted:
            try:
                # Restore only if the most recent read matches the last
                # confirmed probe, so another control change is preserved.
                current = call("live_parameter", address)
                if abs(current["normalized"] - before["normalized"]) <= 1e-7:
                    restored = True
                elif current["normalized"] == latest["normalized"]:
                    restored_value = probe(before["normalized"])
                    restored = abs(restored_value["normalized"] - before["normalized"]) <= 1e-7
                else:
                    restored = False
            except (RuntimeError, ValueError, KeyError, TypeError):
                restored = False
        return {"verified": False, "before": before, "last_readback": latest,
                "readback_before_recovery": failed_readback,
                "original_value_restored": restored, "error": str(exc)}
    return {"verified": True, "before": before, "after": after}


def register(mcp) -> None:
    @mcp.tool(annotations=_READ)
    def live_state() -> dict:
        """Read the live FL project token, transport, selected pattern, tempo, PPQ and track counts."""
        return call("live_state", {})

    @mcp.tool(annotations=_READ)
    def live_list(kind: Kind, start: int | None = None,
                  limit: Annotated[int, Field(ge=1, le=16)] = 6) -> dict:
        """List mixer inserts, global channels, playlist tracks, patterns or marker names. Follow next_start even when the page is empty."""
        return call("live_list", _page(start, limit, kind=kind))

    @mcp.tool(annotations=_READ)
    def live_get(kind: Kind, index: int) -> dict:
        """Read one live item. Channel and mixer indices start at 0, playlist and pattern indices at 1."""
        return call("live_get", {"kind": kind, "index": index})

    @mcp.tool(annotations=_READ)
    def live_effects(index: int, start: int | None = None,
                     limit: Annotated[int, Field(ge=1, le=16)] = 6) -> dict:
        """List effects and empty slots on one mixer insert, with mix levels and the insert FX enable switch."""
        return call("live_effects", _page(start, limit, index=index))

    @mcp.tool(annotations=_READ)
    def live_params(index: int, slot: int = -1, start: int | None = None,
                    limit: Annotated[int, Field(ge=1, le=16)] = 6,
                    match: str | None = None) -> dict:
        """Page named plugin parameters and their live values. Use slot -1 for a global channel, or slot 0–9 for a mixer effect. Match optionally filters by exact name."""
        return call("live_params", _page(start, limit, index=index, slot=slot, match=match))

    @mcp.tool(annotations=_READ)
    def live_parameter(index: int, parameter: int | str, slot: int = -1,
                        project_token: str | None = None) -> dict:
        """Read a plugin parameter by index or a unique exact name, including its normalized and displayed values."""
        return _parameter(index, slot, parameter, project_token)

    @mcp.tool(annotations=_WRITE)
    def live_set_parameter(index: int, parameter: int | str, slot: int = -1,
                           normalized: float | None = None, display: str | None = None,
                           tolerance: float | None = None, project_token: str | None = None) -> dict:
        """Set a plugin parameter using either normalized 0–1 or a display target such as 3.2 s, 9 kHz or Low pass. Display search temporarily probes the control while playback is stopped and checks FL's returned text. Tolerance is expressed in target units."""
        return _set_parameter(index, slot, parameter, normalized, display, tolerance, project_token)

    @mcp.tool(annotations=_READ)
    def live_routes(index: int, start: int | None = None,
                    limit: Annotated[int, Field(ge=1, le=16)] = 6) -> dict:
        """List active sends from a mixer insert and their normalized levels. Follow next_start even when the page is empty."""
        return call("live_routes", _page(start, limit, index=index))

    @mcp.tool(annotations=_READ)
    def live_preflight(start: int | None = None,
                       limit: Annotated[int, Field(ge=1, le=16)] = 6) -> dict:
        """Find populated mixer inserts with effect slots bypassed and report known template link and Channel Rack filter behavior."""
        data = call("live_preflight", _page(start, limit))
        data["warnings"] = _LINK_WARNINGS.copy()
        if data["all_channels"] != data["visible_channels"]:
            data["warnings"].append("The Channel Rack is filtered. Use global channel indices.")
        return data

    @mcp.tool(annotations=_WRITE)
    def live_edit(edit: Edit, project_token: str | None = None) -> dict:
        """Perform a single mixer, channel, playlist or pattern edit and verify readback. For *_db actions use dB, for *_normalized 0–1, and for pan/stereo -1 to 1. Playlist rename and channel retarget require allow_linked after the linked tracks are checked."""
        return _write_edit(edit, _token(project_token))

    @mcp.tool(annotations=_WRITE)
    def live_batch(edits: Annotated[list[Edit], Field(min_length=1, max_length=24)],
                   project_token: str | None = None) -> dict:
        """Preflight up to 24 edits then apply and verify one at a time. Stops at the first failure and reports confirmed edits in order."""
        return _run_batch(edits, project_token)

    @mcp.tool(annotations=_WRITE)
    def live_transport(action: TransportAction, value: str | int | float | None = None,  # noqa: PYI041
                       project_token: str | None = None) -> dict:
        """Play, stop, set mode (song/pattern), seek (absolute ticks), set tempo (BPM), or close FL windows."""
        params = {"_project_token": _token(project_token), "action": action, "value": value}
        call("live_transport", params)
        # FL can queue transport changes. Poll reads only, never toggle twice.
        deadline = time.monotonic() + 1.5
        while True:
            state = call("live_state", {"_project_token": params["_project_token"]})
            if action in ("play", "stop"):
                verified = state["playing"] == (action == "play")
            elif action == "mode":
                verified = state["mode"] == value
            elif action == "seek":
                verified = abs(state["ticks"] - value) <= 1
            elif action == "tempo":
                verified = abs(state["bpm"] - value) <= 0.0011
            else:
                verified = None
            if verified is not False or time.monotonic() >= deadline:
                break
            time.sleep(0.06)
        return dict(state, verified=verified)

    @mcp.tool(annotations=_WRITE)
    def live_new_pattern(name: str, project_token: str | None = None) -> dict:
        """Append, select and name a fresh pattern while playback is stopped."""
        token = _token(project_token)
        result = call("live_new_pattern", {"name": name, "_project_token": token})
        state = call("live_get", {"kind": "pattern", "index": result["index"], "_project_token": token})
        return dict(state, verified=state["name"] == name and state["current"])

    @mcp.tool(annotations=_WRITE)
    def live_add_marker(ticks: int, name: str, project_token: str | None = None) -> dict:
        """Add a marker at a nonzero absolute tick. Readback verifies the name count because FL's API does not expose marker positions."""
        params = {"ticks": ticks, "name": name, "_project_token": _token(project_token)}
        before = call("live_add_marker", params)
        call("live_add_marker", dict(params, apply=True))
        after = call("live_add_marker", params)
        return {"requested_tick": ticks, "name": name, "name_count": after["name_count"],
                "name_verified": after["name_count"] == before["name_count"] + 1}

    @mcp.tool(annotations=_READ)
    def live_steps(channel: int, start: int = 0,
                   count: Annotated[int, Field(ge=1, le=16)] = 16,
                   pattern: int | None = None, include_notes: bool = False) -> dict:
        """Read step sequencer on/off states in the selected pattern. For pitch and velocity, set include_notes and count at most 8."""
        params = {"channel": channel, "start": start, "count": count, "include_notes": include_notes}
        if pattern is not None:
            params["pattern"] = pattern
        return call("live_steps", params)

    @mcp.tool(annotations=_WRITE)
    def live_set_steps(channel: int, pattern: int, start: int,
                       values: Annotated[list[bool], Field(min_length=1, max_length=16)],
                       project_token: str | None = None) -> dict:
        """Set on/off sequencer steps only in the specified current pattern, with a second read of the written page."""
        params = {"channel": channel, "pattern": pattern, "start": start, "count": len(values),
                  "_project_token": _token(project_token)}
        before = call("live_steps", params)
        call("live_steps", dict(params, values=values))
        after = call("live_steps", params)
        return dict(after, before=before["steps"], verified=after["steps"] == values)

    @mcp.tool(annotations=_WRITE)
    def live_set_step_notes(channel: int, pattern: int, start: int,
                            notes: Annotated[list[StepNote], Field(min_length=1, max_length=8)],
                            project_token: str | None = None) -> dict:
        """Set MIDI pitches (0–127, C5 = 60) and velocities (1–127) for consecutive active steps in the selected pattern."""
        params = {"channel": channel, "pattern": pattern, "start": start, "count": len(notes),
                  "include_notes": True, "_project_token": _token(project_token)}
        before = call("live_steps", params)
        call("live_steps", dict(params, notes=notes))
        after = call("live_steps", params)
        verified = all(observed is not None and
                       all(observed.get(key) == value for key, value in requested.items())
                       for observed, requested in zip(after["notes"], notes))
        return dict(after, before=before["notes"], verified=verified)
