# Appended after controller/live.py. No dynamic code or filesystem access.
def _studio_session(p):
    import os

    return dict(
        extension=2,
        windows_pid=os.getpid(),
        drive_c_inode=os.stat("C:\\").st_ino,
        prefix=os.environ.get("WINEPREFIX", "")[:160],
        project_token=_project_token(),
        loading=_project_loading,
        dirty=bool(general.getChangedFlag()),
        title=general.getProjectTitle()[:80],
        channels=channels.channelCount(True),
        popup=bool(ui.isInPopupMenu()),
        focused=ui.getFocusedFormCaption()[:80],
    )


def _studio_menu(p):
    if not ui.isInPopupMenu():
        raise _ClientError("No FL popup menu")
    {
        "down": ui.down,
        "up": ui.up,
        "right": ui.right,
        "left": ui.left,
        "escape": ui.escape,
    }[p["key"]]()
    return {}


def _studio_save(p):
    _live_check_edit(stopped=True)
    if ui.isInPopupMenu() or p.get("confirmed_token") != _project_token():
        raise _ClientError("Dismiss menus and confirm the current project token")
    transport.globalTransport(midi.FPT_Save, 1)
    return {"requested": True}


def _studio_rack(p):
    track = p.get("track")
    if track is None:
        n = channels.channelCount(True)
        return dict(
            count=n,
            last=channels.getChannelName(n - 1, True)[:80] if n else None,
            type=channels.getChannelType(n - 1, True) if n else None,
            plugin=plugins.getPluginName(n - 1, -1, 0, True)[:80]
            if n and plugins.isValid(n - 1, -1, True)
            else None,
        )
    _live_index("mixer", track)
    return dict(
        slots=[
            _live_clip(plugins.getPluginName(track, s, 0, True), 50)
            if plugins.isValid(track, s, True)
            else None
            for s in range(10)
        ],
        enabled=bool(mixer.isTrackSlotsEnabled(track)),
    )


def _studio_filter(p):
    _live_check_edit(stopped=True)
    if ui.isInPopupMenu():
        raise _ClientError("Dismiss the existing menu first")
    total = channels.channelCount(True)
    visible = channels.channelCount(False)
    if p.get("focus") and visible != total:
        ui.showWindow(midi.widChannelRack)
        ui.setFocused(midi.widChannelRack)
    return dict(total=total, visible=visible, focused=bool(ui.getFocused(midi.widChannelRack)))


def _studio_prepare(p):
    _live_check_edit(stopped=True)
    if ui.isInPopupMenu():
        raise _ClientError("Dismiss the existing menu first")
    track = p.get("track")
    ch = None
    if track is not None:
        _live_index("mixer", track)
        if None not in _studio_rack(p)["slots"]:
            raise _ClientError("All ten effect slots are occupied")
        # Never route a template channel just to select an insert. FL can move
        # its locked insert, including plugins, along with it.
        for i in range(channels.channelCount(True)):
            if (
                channels.getTargetFxTrack(i, True) == track
                and channels.getChannelType(i, True) in (1, 2)
                and plugins.isValid(i, -1, True)
            ):
                ch = i
                break
        if ch is None:
            raise _ClientError(
                "No instrument already routed here. Route an unlocked instrument first."
            )
        channels.selectOneChannel(ch, True)
        channels.showEditor(ch, 1, True)
    return {"anchor": ch}


def _studio_browser(p):
    act = p["action"]
    if act == "focus":
        ch = p.get("anchor")
        if ch is not None and (
            channels.channelNumber(1) != ch or not ui.getFocused(midi.widPluginGenerator)
        ):
            raise _ClientError("Could not verify the selected instrument editor")
        ui.showWindow(midi.widBrowser)
        ui.setFocused(midi.widBrowser)
        if not ui.getFocusedNodeCaption():
            ui.navigateBrowserTabs(midi.FPT_Right)
            ui.navigateBrowserTabs(midi.FPT_Left)
    elif act == "top":
        if not ui.getFocusedNodeCaption():
            raise _ClientError("No Browser node selected. Open the All tab.")
        same = 0
        for i in range(48):
            prev = ui.getFocusedNodeCaption()
            cur = ui.navigateBrowser(midi.FPT_Up, False)
            same = same + 1 if cur == prev else 0
            if same >= 4:
                return {"found": True}
        return {"found": False}
    elif act == "find":
        for i in range(36):
            if ui.getFocusedNodeCaption() == p["name"]:
                if p.get("expand"):
                    ui.toggleBrowserNode(1)
                    ui.navigateBrowser(midi.FPT_Down, False)
                return {"found": True}
            if ui.navigateBrowser(midi.FPT_Down, False) == "":
                break
        return {"found": False}
    elif act in ("open", "down", "check"):
        _live_check_edit(stopped=True)
        if (
            ui.getFocusedNodeCaption() != p["name"]
            or ui.getFocusedNodeFileType()
            != (midi.SBN_WAV if p.get("audio") else midi.SBN_FST)
            or bool(ui.isInPopupMenu()) != (act != "open")
        ):
            raise _ClientError("Browser item or popup changed")
        if p.get("track") is not None:
            ch = p["anchor"]
            if (
                channels.channelNumber(1) != ch
                or channels.getTargetFxTrack(ch, True) != p["track"]
                or _studio_rack(p)["slots"] != p["slots"]
            ):
                raise _ClientError("Destination changed")
        if act == "check":
            return {"checked": True}
        if act == "down":
            ui.navigateBrowserMenu(midi.FPT_Down, False)
        else:
            ui.selectBrowserMenuItem()
    else:
        raise _ClientError("Unknown Browser operation")
    return {}


def _studio_tweak(p):
    _live_check_edit(stopped=True)
    i, s, name, count = _live_plugin(p)
    param = _live_number(p["parameter"], "parameter", 0, count - 1, True)
    label = plugins.getParamName(param, i, s, True)
    if not label:
        raise _ClientError("Cannot verify an unnamed parameter")
    if p["action"] == "focus":
        if s < 0:
            channels.selectOneChannel(i, True)
            channels.showEditor(i, 1, True)
        else:
            mixer.focusEditor(i, s)
    elif p["action"] == "tweak":
        if not ui.getFocused(
            midi.widPluginGenerator if s < 0 else midi.widPluginEffect
        ):
            raise _ClientError("Plugin editor lost focus")
        expected_id = i if s < 0 else ((i << 6) + s) << 16
        if ui.getFocusedFormID() != expected_id:
            raise _ClientError("Focused editor does not match the requested plugin")
        v = plugins.getParamValue(param, i, s, True)
        try:
            plugins.setParamValue(
                v + 0.02 if v < 0.97 else v - 0.02, param, i, s, _LIVE_PICKUP, True
            )
        finally:
            plugins.setParamValue(v, param, i, s, _LIVE_PICKUP, True)
        return {"original": v}
    return dict(
        plugin=name[:100],
        parameter=label[:100],
        target=(channels.getChannelName(i, True) if s < 0 else mixer.getTrackName(i))[
            :100
        ],
    )


_HANDLERS.update(
    {
        "studio_session": _studio_session,
        "studio_menu": _studio_menu,
        "studio_save": _studio_save,
        "studio_rack": _studio_rack,
        "studio_prepare": _studio_prepare,
        "studio_filter": _studio_filter,
        "studio_browser": _studio_browser,
        "studio_tweak": _studio_tweak,
    }
)


def _studio_curve(p):
    _live_check_edit(stopped=True)
    ch = _live_index("channel", p["channel"])
    if channels.getChannelType(ch, True) != 5:
        raise _ClientError("Select an automation clip channel")
    title = channels.getChannelName(ch, True)
    if not title or any(
        i != ch and channels.getChannelName(i, True) == title
        for i in range(channels.channelCount(True))
    ):
        raise _ClientError("The automation channel needs a unique name")
    if p.get("show"):
        if ui.isInPopupMenu():
            raise _ClientError("Dismiss the existing menu first")
        channels.showCSForm(ch, 1, True)
    return {"title": title, "focused": ui.getFocusedFormCaption() == title}


_HANDLERS["studio_curve"] = _studio_curve


def _studio_range(p):
    if p.get("apply"):
        _live_check_edit(stopped=True)
        if p.get("start") is None:
            arrangement.selectionClear()
        else:
            start = _live_number(p["start"], "start tick", 0, 2147483646, True)
            end = _live_number(p["end"], "end tick", start + 1, 2147483647, True)
            arrangement.selectionSet(start, end)
    return dict(
        active=bool(arrangement.selectionIsActive()),
        start=arrangement.selectionStart(),
        end=arrangement.selectionEnd(),
        ppq=general.getRecPPQ(),
    )


def _studio_mixer_tweak(p):
    _live_check_edit(stopped=True)
    if ui.isInPopupMenu():
        raise _ClientError("Dismiss the existing menu first")
    control = p["control"]
    if control == "tempo":
        v = _h_get_tempo({})["bpm"]
        direction = 1 if v < 998 else -1
        try:
            transport.globalTransport(midi.FPT_TempoJog, direction)
            transport.globalTransport(midi.FPT_TempoJog, -direction)
        finally:
            if abs(_h_get_tempo({})["bpm"] - v) > 0.0001:
                _h_set_tempo({"bpm": v})
        return dict(label="Tempo", caption="Tempo", value=v)
    i = _live_index("mixer", p["index"])
    read, write, label = {
        "volume": (mixer.getTrackVolume, mixer.setTrackVolume, "Volume"),
        "pan": (mixer.getTrackPan, mixer.setTrackPan, "Panning"),
    }[control]
    v = read(i)
    try:
        write(i, v + 0.01 if v < 0.98 else v - 0.01, _LIVE_PICKUP)
    finally:
        write(i, v, _LIVE_PICKUP)
    return dict(label=label, caption=mixer.getTrackName(i) + " - " + label, value=v)


_HANDLERS.update(
    {"studio_range": _studio_range, "studio_mixer_tweak": _studio_mixer_tweak}
)


def _playlist_hint(p):
    _live_check_edit(stopped=True)
    if ui.isInPopupMenu() or not ui.getFocused(midi.widPlaylist):
        raise _ClientError("Focus the docked Playlist and close any open menus")
    result = {"hint": _live_clip(ui.getHintMsg(), 128), "ppq": general.getRecPPQ(),
              "ppb": general.getRecPPB(), "project_token": _project_token()}
    if "tick" in p:
        tick = _live_number(p["tick"], "tick", 0, 2147483647, True)
        result["time_display"] = arrangement.currentTimeHint(1, tick)
    return result


_HANDLERS["studio_playlist_hint"] = _playlist_hint


def _playlist_tool(p):
    _playlist_hint(p)
    tools = {"draw": midi.EETool_Pencil, "select": midi.EETool_Sel}
    playlist.selectTool(tools[p["tool"]])
    return {}


_HANDLERS["studio_playlist_tool"] = _playlist_tool


_undo_generation = 0
_previous_refresh = OnRefresh


def OnRefresh(flags):
    global _undo_generation
    if flags & 131072:
        _undo_generation += 1
    _previous_refresh(flags)


def _playlist_history(p):
    _live_check_edit(stopped=True)
    return dict(generation=_undo_generation, pos=general.getUndoHistoryPos(), count=general.getUndoHistoryCount(),
                last=general.getUndoHistoryLast(), hint=_live_clip(general.getUndoLevelHint(), 160))


_HANDLERS["studio_playlist_history"] = _playlist_history


def _playlist_undo_step(p):
    state = _playlist_history(p)
    if ui.isInPopupMenu() or not ui.getFocused(midi.widPlaylist) or state != p["expected"]:
        raise _ClientError("The Playlist or undo history changed before rollback")
    general.undoUp()
    return {"requested": True}


_HANDLERS["studio_playlist_undo_step"] = _playlist_undo_step


def _mixer_slot_target(p):
    _live_check_edit(stopped=True)
    index = _live_index("mixer", p["track"])
    if p.get("focus"):
        if ui.isInPopupMenu():
            raise _ClientError("Close the current menu before choosing a mixer slot")
        mixer.setActiveTrack(index)
        ui.showWindow(midi.widMixer)
        ui.setFocused(midi.widMixer)
    if mixer.trackNumber() != index:
        raise _ClientError("Mixer insert selection changed")
    return _studio_rack({"track": index})


_HANDLERS["studio_mixer_slot_target"] = _mixer_slot_target


def _mixer_effect_undo(p):
    state = _playlist_history(p)
    track = _live_index("mixer", p["track"])
    slot = _live_number(p["slot"], "slot", 0, 9, True)
    if (ui.isInPopupMenu() or not ui.getFocused(midi.widMixer)
            or mixer.trackNumber() != track or state != p["expected"]
            or p.get("confirmed_token") != _project_token()):
        raise _ClientError("The mixer, project or undo history changed before rollback")
    args = dict(index=track, slot=slot, expected_plugin="Fruity Balance", expected_count=2)
    _live_plugin(args)
    if ([round(plugins.getParamValue(i, track, slot, True), 8) for i in range(2)] != p["values"]
            or round(mixer.getPluginMixLevel(track, slot), 5) != p["mix"]):
        raise _ClientError("The inserted effect changed before rollback")
    general.undoUp()
    return {"requested": True}


_HANDLERS["studio_mixer_effect_undo"] = _mixer_effect_undo
