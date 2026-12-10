# Appended to the controller. A separate generated Piano Roll script adds
# the notes and reports what it observed using FL's Piano Roll API.

def _notes_target(p):
    _live_check_edit(stopped=True)
    index = _live_index("channel", p.get("channel"))
    pattern = _live_number(p.get("pattern"), "pattern", 1, patterns.patternMax(), True)
    if patterns.patternNumber() != pattern:
        raise _ClientError("Select the requested pattern before editing its Piano Roll",
                           code="pattern_changed")
    if channels.getChannelType(index, True) not in (0, 1, 2, 3):
        raise _ClientError("Select an instrument, sampler, or layer channel for notes")
    name = channels.getChannelName(index, True)
    if p.get("expected_channel_name") is not None and p["expected_channel_name"] != name:
        raise _ClientError("The target channel name changed", code="channel_changed")
    if p.get("open"):
        if ui.isInPopupMenu():
            raise _ClientError("Close the open FL menu before opening the Piano Roll")
        event = channels.getRecEventId(index, True) + midi.REC_Chan_PianoRoll
        ui.openEventEditor(event, midi.EE_PR)
    return {"project_token": _project_token(), "channel": index, "channel_name": _live_clip(name, 208),
            "pattern": pattern, "ppq": general.getRecPPQ(),
            "selected_channel": channels.channelNumber(),
            "piano_visible": bool(ui.getVisible(midi.widPianoRoll)),
            "piano_caption": _live_clip(ui.getFocusedFormCaption(), 100),
            "menu_open": bool(ui.isInPopupMenu())}


_HANDLERS.update({"live_notes_target": _notes_target})
