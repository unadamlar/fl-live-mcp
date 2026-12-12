"""Read the timing hint FL displays for a visible Playlist clip."""

import re
from io import BytesIO
from typing import Annotated

from fastmcp.utilities.types import Image
from pydantic import Field

from .bridge import call
from .windows import _WindowSession

_TIME = r"[0-9]+:[0-9]+:[0-9]+"


def fl_playlist_view() -> Image:
    """Capture the focused, docked Playlist. Use image-local pixels for fl_probe_playlist_clip."""
    call("studio_playlist_hint")
    view = _WindowSession.connect().capture("capture-playlist")
    png = BytesIO()
    view.save(png, "PNG")
    call("studio_playlist_hint")
    return Image(data=png.getvalue(), format="png")


def fl_probe_playlist_clip(
    width: Annotated[int, Field(ge=1, le=5000)],
    height: Annotated[int, Field(ge=1, le=5000)],
    x: Annotated[int, Field(ge=0)],
    y: Annotated[int, Field(ge=0)],
) -> dict:
    """Read FL's displayed start and length at a visible clip in the focused docked Playlist. Supply dimensions and a clip point from fl_playlist_view. Draw mode and bar/step/tick hints are supported. Reports the surface clip only."""
    if x >= width or y >= height:
        raise ValueError("Choose a point inside the Playlist image")
    call("studio_playlist_hint")
    session = _WindowSession.connect()
    point = (width, height, x, y)
    # Force a different hint first so a delayed or ignored hover cannot
    # pass just because FL retained the last clip's timing.
    session.run("playlist-ruler", *point)
    ruler = call("studio_playlist_hint")["hint"]
    if not re.fullmatch(_TIME, ruler):
        raise RuntimeError("FL did not report a position on the Playlist ruler")
    session.run("playlist-hover", *point)
    result = call("studio_playlist_hint")
    timing = re.fullmatch(rf"({_TIME}) for ({_TIME})", result["hint"])
    if not timing:
        raise RuntimeError(
            "FL did not report clip timing here. Inspect the Playlist view and Draw tool."
        )
    return {
        "project_token": result["project_token"],
        "ppq": result["ppq"],
        "start_display": timing[1],
        "length_display": timing[2],
        "ruler_display": ruler,
    }


def register(mcp):
    from .playlist_autosave import (
        fl_playlist_edit_group_unsaved,
        fl_playlist_edit_unsaved,
        fl_playlist_watch_autosave,
        fl_rollback_playlist_edit_unsaved,
    )
    from .playlist_edit import fl_playlist_edit_and_save, fl_playlist_inspect_and_save
    from .playlist_group import fl_playlist_edit_group_and_save
    from .playlist_undo import fl_rollback_playlist_edit_and_save

    mcp.tool(fl_playlist_edit_group_unsaved)
    mcp.tool(fl_rollback_playlist_edit_unsaved)
    mcp.tool(fl_playlist_edit_unsaved)
    mcp.tool(fl_playlist_watch_autosave, annotations={"readOnlyHint": True})
    mcp.tool(fl_rollback_playlist_edit_and_save)
    mcp.tool(fl_playlist_edit_group_and_save)
    mcp.tool(fl_playlist_edit_and_save)
    mcp.tool(fl_playlist_inspect_and_save)
    mcp.tool(fl_playlist_view, annotations={"readOnlyHint": True})
    mcp.tool(fl_probe_playlist_clip, annotations={"readOnlyHint": True})
