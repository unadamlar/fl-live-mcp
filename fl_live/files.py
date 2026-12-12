"""Register the saved-project and audio-file tools."""

from .files_ab import add_ab_entry
from .files_audio import measure_audio, plan_reference_match, prepare_ab_entry
from .files_flp import build_song_file, check_template, inspect_file


from .playlist_records import compare_playlist_files, playlist_inventory


def register(mcp) -> None:
    mcp.tool(playlist_inventory, name="fl_playlist_file_inventory")
    mcp.tool(compare_playlist_files, name="fl_compare_playlist_files")
    mcp.tool(inspect_file, name="fl_inspect_file")
    mcp.tool(check_template, name="fl_check_template")
    mcp.tool(build_song_file, name="fl_build_song_file")
    mcp.tool(measure_audio, name="fl_measure_audio")
    mcp.tool(plan_reference_match, name="fl_plan_reference_match")
    mcp.tool(prepare_ab_entry, name="fl_prepare_ab_entry")
    mcp.tool(add_ab_entry, name="fl_add_ab_entry")
