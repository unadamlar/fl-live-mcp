"""Portable, explicit control snapshots. No automatic files or undo guessing."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .bridge import call
from .live import _set_parameter, _write_edit


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Control(Strict):
    index: int = Field(ge=0)
    slot: int = Field(ge=-1, le=9)
    parameter: int = Field(ge=0)


class Setting(Control):
    plugin: str
    name: str
    normalized: float = Field(ge=0, le=1)


class Strip(Strict):
    kind: Literal["mixer", "channel"]
    index: int = Field(ge=0)
    name: str
    normalized: float = Field(ge=0, le=1)
    pan: float = Field(ge=-1, le=1)
    mute: bool


class Snapshot(Strict):
    project_token: str
    strips: list[Strip] = Field(max_length=128)
    parameters: list[Setting] = Field(max_length=96)


def fl_mix_snapshot(
    mixers: list[int] | None = None,
    channels: list[int] | None = None,
    parameters: list[Control] | None = None,
) -> dict:
    """Capture selected faders, pans, mutes and individual normalized plugin controls. Keep the returned JSON for fl_restore_mix in this session. No file is written."""
    token = call("studio_session", {})["project_token"]
    strips = []
    settings = []
    if len(mixers or []) + len(channels or []) > 128 or len(parameters or []) > 96:
        raise ValueError("Select up to 128 strips and 96 plugin controls")
    for kind, indices in (("mixer", mixers), ("channel", channels)):
        for i in dict.fromkeys(indices or []):
            row = call("live_get", dict(kind=kind, index=i))
            if row.get("name_truncated"):
                raise ValueError("Strip name is too long to check reliably")
            strips.append(
                Strip(
                    kind=kind,
                    index=i,
                    name=row["name"],
                    normalized=row["volume"]["normalized"],
                    pan=row["pan"],
                    mute=row["mute"],
                )
            )
    for address in parameters or []:
        coords = address.model_dump(include={"index", "slot", "parameter"})
        row = call("live_parameter", coords)
        settings.append(
            Setting(
                **coords,
                plugin=row["plugin"],
                name=row["name"],
                normalized=row["normalized"],
            )
        )
    if not strips and not settings:
        raise ValueError("Choose mixer indices, global channels or plugin parameters")
    return Snapshot(
        project_token=token, strips=strips, parameters=settings
    ).model_dump()


def fl_restore_mix(snapshot: Snapshot, apply: bool = False) -> dict:
    """Preview or restore a fl_mix_snapshot. Requires the same open session, matching names and stopped playback. Only captured controls are affected. Partial progress is reported on failure."""
    state = call("live_state", {})
    if (
        state["project_token"] != snapshot.project_token
        or state["playing"]
        or state["recording"]
    ):
        raise ValueError(
            "Restore requires the original open project and stopped transport"
        )
    changes = []
    identities = []
    for strip in snapshot.strips:
        row = call("live_get", dict(kind=strip.kind, index=strip.index))
        if row.get("name_truncated") or row["name"] != strip.name:
            raise ValueError(f"{strip.kind} {strip.index} changed identity")
        for field in ("normalized", "pan", "mute"):
            value = getattr(strip, field)
            old = row["volume"][field] if field == "normalized" else row[field]
            if old != value:
                identities.append(strip.name)
                changes.append(
                    dict(
                        action=strip.kind + "_" + field, index=strip.index, value=value
                    )
                )
    for setting in snapshot.parameters:
        coords = setting.model_dump(include={"index", "slot", "parameter"})
        row = call("live_parameter", coords)
        if (row["plugin"], row["name"]) != (setting.plugin, setting.name):
            raise ValueError(f"Plugin or control changed at {coords}")
        if row["normalized"] != setting.normalized:
            identities.append((setting.plugin, setting.name))
            changes.append(dict(**coords, normalized=setting.normalized))
    if not apply:
        return dict(preview=True, changes=changes)
    done = []
    for change, identity in zip(changes, identities, strict=True):
        try:
            if "action" in change:
                result = _write_edit(
                    dict(change, restore_name=identity), snapshot.project_token
                )
            else:
                result = _set_parameter(
                    **change,
                    restore_identity=identity,
                    display=None,
                    tolerance=None,
                    project_token=snapshot.project_token,
                )
            if not result["verified"]:
                raise RuntimeError(str(result))
            done.append(change)
        except Exception as exc:
            return dict(verified=False, completed=done, inspect=change, error=str(exc))
    return dict(verified=True, completed=done)


def register(mcp):
    mcp.tool(fl_mix_snapshot, annotations={"readOnlyHint": True})
    mcp.tool(fl_restore_mix)
