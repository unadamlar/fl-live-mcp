"""FL Live MCP stdio entry point."""

from contextlib import nullcontext
from functools import wraps

from .windows import bind_window

from fastmcp import FastMCP

from .bridge import fl_status, operation


WINDOW_TOOLS = {
    "fl_show_all_channels",
    "fl_insert_plugin",
    "fl_insert_mixer_effect",
    "fl_add_kontakt_instrument",
    "fl_import_wav",
    "fl_create_automation",
    "fl_automate_mixer",
    "fl_read_curve",
    "fl_set_curve",
    "fl_save_as",
    "fl_render_wav",
    "fl_ensure_piano_notes",
    "fl_inspect_piano_notes",
    "fl_replace_piano_notes",
    "fl_rollback_piano_notes",
    "fl_playlist_view",
    "fl_playlist_watch_autosave",
    "fl_playlist_edit_unsaved",
    "fl_playlist_edit_group_unsaved",
    "fl_rollback_playlist_edit_unsaved",
    "fl_playlist_edit_and_save",
    "fl_rollback_playlist_edit_and_save",
    "fl_playlist_edit_group_and_save",
    "fl_playlist_inspect_and_save",
    "fl_probe_playlist_clip",
}


class LockedTools:
    """Lock inside the worker thread, including when a client cancels its request."""

    def __init__(self, server):
        self.server = server

    def tool(self, fn=None, **kwargs):
        def decorate(f):
            @wraps(f)
            def locked(*a, **kw):
                with (
                    operation(),
                    bind_window() if f.__name__ in WINDOW_TOOLS else nullcontext(),
                ):
                    return f(*a, **kw)

            # FastMCP resolves postponed annotations using the wrapper's globals.
            import typing

            locked.__annotations__ = typing.get_type_hints(f, include_extras=True)
            return self.server.tool(locked, **kwargs)

        return decorate(fn) if fn else decorate


def build():
    from . import curves, effect_slot, files, kontakt, live, notes, playlist, score, recall, studio, windows

    server = FastMCP(
        "FL Live",
        instructions=(
            "Use fl_status first for live operations. Work in the user's open FL Studio. "
            "Only save on explicit request. Do not race another client or the user. "
            "After a timeout inspect the project before retrying. Disk-only builds do not change the open project."
        ),
    )
    server.tool(fl_status, annotations={"readOnlyHint": True})
    tools = LockedTools(server)
    for module in (studio, live, files, windows, recall, curves, notes, playlist, score, effect_slot, kontakt):
        module.register(tools)
    return server


if __name__ == "__main__":
    build().run(transport="stdio", show_banner=False)
