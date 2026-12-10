# Appended to the MIT-licensed FLStudioMCP device script. FL provides the
# mixer, channels, plugins, playlist, patterns, general, transport and midi modules.

_LIVE_PICKUP = getattr(midi, "PIM_None", 0)
_LIVE_BUDGET = 575


def _live_number(value, name, low, high, integer=False):
    types = (int,) if integer else (int, float)
    if type(value) not in types or not low <= value <= high:
        raise _ClientError("%s must be %s between %s and %s" %
                           (name, "an integer" if integer else "a number", low, high))
    return value


def _live_bool(value, name):
    if type(value) is not bool:
        raise _ClientError("%s must be true or false" % name)
    return value


def _live_str(value, name, budget):
    if (not isinstance(value, str) or not value.strip() or
            any(ord(c) < 32 or ord(c) == 127 for c in value) or
            len(json.dumps(value)) - 2 > budget):
        raise _ClientError("%s is empty, too long, or contains control characters" % name)
    return value


def _live_clip(value, budget):
    value = str(value or "")[:budget]
    while len(json.dumps(value)) - 2 > budget:
        value = value[:-1]
    return value


def _live_patterns():
    # FL counts populated patterns. A project with only pattern 99 can report 1.
    current = patterns.patternNumber()
    return [i for i in range(1, patterns.patternMax() + 1)
            if i == current or not patterns.isPatternDefault(i)]


def _live_bounds(kind):
    if kind == "mixer":
        # getTrackCount omits Master and the special Current utility track.
        return 0, mixer.getTrackCount() + 1
    if kind == "channel":
        return 0, channels.channelCount(True)
    if kind == "playlist":
        return 1, playlist.trackCount() + 1
    if kind == "pattern":
        return 1, patterns.patternMax() + 1
    if kind == "marker":
        return 0, 256
    raise _ClientError("Unknown item kind")


def _live_index(kind, index):
    first, end = _live_bounds(kind)
    return _live_number(index, kind + " index", first, end - 1, True)


def _live_check_edit(stopped=False):
    if _project_loading or not general.safeToEdit():
        raise _ClientError("FL Studio is loading or busy", code="project_busy")
    if _is_recording() or (stopped and _is_playing()):
        raise _ClientError("Stop playback and disarm recording to use this operation"
                           if stopped else "Disarm recording to edit the project",
                           code="transport_busy")


def _live_state(p):
    state = _live_transport_read()
    state.update(project_token=_project_token(), project_loading=_project_loading,
                 safe_to_edit=bool(general.safeToEdit()), dirty=bool(general.getChangedFlag()),
                 pattern=patterns.patternNumber(), ppq=general.getRecPPQ(),
                 channel_count=channels.channelCount(True), visible_channels=channels.channelCount(),
                 mixer_count=_live_bounds("mixer")[1], playlist_count=playlist.trackCount(),
                 pattern_count=patterns.patternCount(), active_mixer=mixer.trackNumber())
    return state


def _live_transport_read():
    return {"playing": _is_playing(), "recording": _is_recording(),
            "mode": "song" if transport.getLoopMode() else "pattern",
            "ticks": int(transport.getSongPos(2)), "bpm": round(_h_get_tempo({})["bpm"], 3)}


def _live_transport(p):
    action = p["action"]
    if action == "play":
        if _is_recording():
            raise _ClientError("Disarm recording before starting playback")
        if not _is_playing():
            transport.start()
    elif action == "stop":
        if _is_playing():
            transport.stop()
    elif action == "mode":
        mode = p.get("value")
        if mode not in ("song", "pattern"):
            raise _ClientError("mode must be song or pattern")
        _live_check_edit()
        if bool(transport.getLoopMode()) != (mode == "song"):
            transport.setLoopMode()
    elif action == "seek":
        ticks = _live_number(p.get("value"), "ticks", 0, 2147483647, True)
        _live_check_edit()
        transport.setSongPos(ticks, 2)
    elif action == "tempo":
        bpm = _live_number(p.get("value"), "BPM", 10, 999)
        _live_check_edit()
        _h_set_tempo({"bpm": round(bpm, 3)})
    elif action == "close_windows":
        transport.globalTransport(midi.FPT_F12, 1)
    else:
        raise _ClientError("Unknown transport action")
    return _live_transport_read()


def _live_volume(kind, index):
    if kind == "mixer":
        normalized = mixer.getTrackVolume(index)
        db = mixer.getTrackVolume(index, 1)
    else:
        normalized = channels.getChannelVolume(index, 0, True)
        db = channels.getChannelVolume(index, 1, True)
    return {"normalized": round(normalized, 7),
            "db": round(db, 3) if normalized > 0.0 and math.isfinite(db) else None}


def _live_name(kind, index):
    if kind == "mixer":
        return mixer.getTrackName(index)
    if kind == "channel":
        return channels.getChannelName(index, True)
    if kind == "playlist":
        return playlist.getTrackName(index)
    if kind == "marker":
        return arrangement.getMarkerName(index)
    return patterns.getPatternName(index)


def _live_item(kind, i, name_budget):
    name = _live_name(kind, i)
    result = {"index": i, "name": _live_clip(name, name_budget)}
    if result["name"] != name:
        result["name_truncated"] = True
    if kind == "mixer":
        result.update(volume=_live_volume(kind, i), pan=round(mixer.getTrackPan(i), 5),
                      solo=bool(mixer.isTrackSolo(i)), mute=bool(mixer.isTrackMuted(i)),
                      fx_enabled=bool(mixer.isTrackSlotsEnabled(i)),
                      stereo_separation=round(mixer.getTrackStereoSep(i), 5))
    elif kind == "channel":
        result.update(volume=_live_volume(kind, i), pan=round(channels.getChannelPan(i, True), 5),
                      solo=bool(channels.isChannelSolo(i, True)),
                      mute=bool(channels.isChannelMuted(i, True)),
                      target_mixer=channels.getTargetFxTrack(i, True),
                      type=channels.getChannelType(i, True))
    elif kind == "playlist":
        result.update(solo=bool(playlist.isTrackSolo(i)), mute=bool(playlist.isTrackMuted(i)))
    elif kind == "pattern":
        result.update(length_steps=patterns.getPatternLength(i),
                      current=i == patterns.patternNumber())
    return result


def _live_page(p, first, end, read_item, scan=40, **metadata):
    start = _live_number(p.get("start", first), "start", first, end, True)
    limit = _live_number(p.get("limit", 6), "limit", 1, 16, True)
    result = dict(metadata, start=start, next_start=None, items=[])
    stop = min(end, start + scan)
    i = start
    while i < stop and len(result["items"]) < limit:
        item = read_item(i)
        if item is not None:
            result["items"].append(item)
            # Check the whole wire payload including the cursor to be returned.
            result["next_start"] = i
            envelope = {"v": PROTOCOL_VERSION, "ok": True, "data": result}
            if len(json.dumps(envelope, separators=(",", ":"))) > _LIVE_BUDGET:
                result["items"].pop()
                if i == start:
                    raise _ClientError("An item exceeds the MIDI response budget")
                break
        i += 1
    result["next_start"] = i if i < end else None
    return result


def _live_list(p):
    kind = p["kind"]
    first, end = _live_bounds(kind)
    if kind == "pattern":
        indices = set(_live_patterns())
        return _live_page(p, first, max(indices) + 1,
                          lambda i: _live_item(kind, i, 100) if i in indices else None,
                          scan=end, kind=kind, count=len(indices))
    if kind == "marker":
        def marker(i):
            name = _live_name(kind, i)
            return {"index": i, "name": _live_clip(name, 100)} if name else None

        # FL has no marker-count getter. Blank names are holes, and scans are
        # paged so an empty project does not make one large callback.
        return _live_page(p, first, end, marker, kind=kind, maximum_index=end - 1)
    return _live_page(p, first, end, lambda i: _live_item(kind, i, 100),
                      kind=kind, count=end - first)


def _live_get(p):
    kind = p["kind"]
    return _live_item(kind, _live_index(kind, p.get("index")), 240)


def _live_effects(p):
    track = _live_index("mixer", p.get("index"))

    def slot_item(slot):
        if not plugins.isValid(track, slot, True):
            return {"slot": slot, "plugin": None}
        return {"slot": slot, "plugin": _live_clip(plugins.getPluginName(track, slot, 0, True), 100),
                "mix": round(mixer.getPluginMixLevel(track, slot), 5)}

    return _live_page(p, 0, 10, slot_item, index=track,
                      fx_enabled=bool(mixer.isTrackSlotsEnabled(track)))


def _live_plugin(p):
    slot = _live_number(p.get("slot", -1), "slot", -1, 9, True)
    kind = "channel" if slot == -1 else "mixer"
    index = _live_index(kind, p.get("index"))
    if not plugins.isValid(index, slot, True):
        raise _ClientError("No plugin at this %s index and slot" % kind)
    name = plugins.getPluginName(index, slot, 0, True)
    count = plugins.getParamCount(index, slot, True)
    if p.get("expected_plugin") is not None and p["expected_plugin"] != name:
        raise _ClientError("Plugin changed; re-list its parameters", code="plugin_changed")
    if p.get("expected_count") is not None and p["expected_count"] != count:
        raise _ClientError("Plugin parameter count changed; re-list its parameters", code="plugin_changed")
    return index, slot, name, count


def _live_param_details(index, slot, param, budget=150):
    value = plugins.getParamValue(param, index, slot, True)
    try:
        display = plugins.getParamValueString(param, index, slot, True)
    except (NotImplementedError, AttributeError):
        display = None
    return {"parameter": param,
            "name": _live_clip(plugins.getParamName(param, index, slot, True), budget),
            "normalized": round(value, 8) if math.isfinite(value) else None,
            "display": _live_clip(display, budget)}


def _live_params(p):
    index, slot, name, count = _live_plugin(p)
    match = p.get("match")
    if match is not None:
        match = _live_str(match, "parameter name", 240).strip().casefold()

    def item(param):
        label = plugins.getParamName(param, index, slot, True)
        if label and (match is None or label.strip().casefold() == match):
            return _live_param_details(index, slot, param, 68)
        return None

    # A wrapper plugin can publish thousands of mostly empty slots. Every
    # page reports the next index to scan, even if it found no named controls.
    return _live_page(p, 0, count, item, 96 if match is not None else 40,
                      index=index, slot=slot, plugin=_live_clip(name, 110), total=count,
                      project_token=_project_token())


def _live_param_target(p):
    index, slot, name, count = _live_plugin(p)
    param = _live_number(p.get("parameter"), "parameter index", 0, count - 1, True)
    label = plugins.getParamName(param, index, slot, True)
    if p.get("expected_name") is not None and p["expected_name"] != label:
        raise _ClientError("Parameter name changed; re-list the plugin", code="plugin_changed")
    return index, slot, name, count, param


def _live_parameter(p):
    index, slot, name, count, param = _live_param_target(p)
    return dict(_live_param_details(index, slot, param), index=index, slot=slot,
                plugin=_live_clip(name, 100), total=count, project_token=_project_token())


def _live_param_write(p):
    index, slot, _, _, param = _live_param_target(p)
    value = _live_number(p.get("normalized"), "normalized value", 0, 1)
    expected = p.get("expected_value")
    if expected is not None and abs(plugins.getParamValue(param, index, slot, True) - expected) > 1e-7:
        raise _ClientError("Parameter value changed during the operation", code="parameter_changed")
    _live_check_edit(stopped=p.get("calibrating", False))
    plugins.setParamValue(value, param, index, slot, _LIVE_PICKUP, True)
    # Display readback is a separate callback to avoid returning a stale value.
    return {"wrote": True}


def _live_routes(p):
    src = _live_index("mixer", p.get("index"))

    def route(dst):
        if src != dst and mixer.getRouteSendActive(src, dst):
            return {"index": dst, "name": _live_clip(mixer.getTrackName(dst), 110),
                    "normalized": round(mixer.getRouteToLevel(src, dst), 7)}
        return None

    return _live_page(p, 0, _live_bounds("mixer")[1], route, 40, index=src)


def _live_set_db(kind, index, put, target):
    _live_check_edit(stopped=True)
    before = _live_volume(kind, index)
    if before["db"] is not None and abs(before["db"] - target) <= 0.02:
        return
    lo, hi = 0.0, 1.0
    best, error = None, float("inf")
    try:
        # Use the fader's own dB readback. FL's normalized fader position
        # follows a nonlinear curve, and channel and mixer ranges can differ.
        for _ in range(19):
            candidate = (lo + hi) / 2
            put(candidate)
            read = _live_volume(kind, index)
            db = read["db"]
            if db is not None and abs(db - target) < error:
                best, error = candidate, abs(db - target)
            if error <= 0.02:
                break
            if db is None or db < target:
                lo = candidate
            else:
                hi = candidate
        if best is None or error > 0.1:
            raise _ClientError("Requested dB level is out of range or could not be matched")
        put(best)
    except Exception:
        put(before["normalized"])
        raise


def _live_apply_value(p, read, write, value, tolerance=0.0):
    before = read()
    output = {"value": before, "matched": (abs(before - value) <= tolerance
              if type(before) in (int, float) and type(value) in (int, float)
              else before == value)}
    if p.get("apply", False) and not output["matched"]:
        _live_check_edit()
        write(value)
    return output


def _live_edit(p):
    action = p["action"]
    if not isinstance(action, str) or "_" not in action:
        raise _ClientError("Unknown edit action")
    kind, control = action.split("_", 1)
    planned = p.get("apply") or p.get("preflight")
    if planned:
        _live_check_edit(stopped=control == "db")
    i = _live_index(kind, p.get("index"))
    if "restore_name" in p:
        _live_check_edit(stopped=True)
        if _live_name(kind,i) != p["restore_name"]:
            raise _ClientError("Restore target changed identity")
    value = p.get("value")
    pickup = _LIVE_PICKUP
    if control == "name":
        value = _live_str(value, "name", 208)
        if kind == "playlist" and planned and p.get("allow_linked") is not True:
            raise _ClientError("Playlist rename can rename a linked channel or insert; check the link first")
        if kind == "channel":
            write = lambda x: channels.setChannelName(i, x, True)
        elif kind == "mixer":
            write = lambda x: mixer.setTrackName(i, x)
        elif kind == "playlist":
            write = lambda x: playlist.setTrackName(i, x)
        elif kind == "pattern":
            write = lambda x: patterns.setPatternName(i, x)
        else:
            raise _ClientError("Unknown rename target")
        return _live_apply_value(p, lambda: _live_clip(_live_name(kind, i), 210),
                                 write, value)

    if action == "pattern_select":
        return _live_apply_value(p, patterns.patternNumber, patterns.jumpToPattern, i)
    if action == "mixer_select":
        return _live_apply_value(p, mixer.trackNumber, mixer.setActiveTrack, i)
    if action == "channel_select":
        if planned and not any(channels.getChannelIndex(j) == i for j in range(channels.channelCount(False))):
            raise _ClientError("Channel hidden by the rack filter. Run fl_show_all_channels first.")
        return _live_apply_value(p, lambda: channels.channelNumber(1),
                                 lambda x: channels.selectOneChannel(x, True), i)

    if control in ("normalized", "db") and kind in ("channel", "mixer"):
        put = (lambda x: mixer.setTrackVolume(i, x, pickup)) if kind == "mixer" else (
            lambda x: channels.setChannelVolume(i, x, pickup, True))
        if control == "normalized":
            value = _live_number(value, "normalized volume", 0, 1)
            write = put
            tolerance = 0.00015
        else:
            value = _live_number(value, "fader dB", -100, 12)
            write = lambda x: _live_set_db(kind, i, put, x)
            tolerance = 0.1
        return _live_apply_value(p, lambda: _live_volume(kind, i)[control],
                                 write, value, tolerance)

    if action == "channel_route":
        target = _live_index("mixer", value)
        before = channels.getTargetFxTrack(i, True)
        if planned and before != target and p.get("allow_linked") is not True:
            raise _ClientError("Retargeting a locked channel can move its whole mixer insert; check the lock first")
        if p.get("apply") and before != target:
            _live_check_edit()
            has_source = 0 < before < _live_bounds("mixer")[1]
            old_source = mixer.getTrackName(before) if has_source else None
            old_target = mixer.getTrackName(target)
            channels.setTargetFxTrack(i, target, True)
            moved = (old_target != mixer.getTrackName(target) or
                     (has_source and old_source != mixer.getTrackName(before)))
            return {"value": before, "matched": False, "insert_move_detected": moved}
        return {"value": before, "matched": before == target}

    if action == "mixer_route":
        dst = _live_index("mixer", p.get("destination"))
        if i in (0, dst):
            raise _ClientError("Send source must be an insert and differ from its destination")
        enabled = _live_bool(value, "route state")
        level = p.get("level")
        if level is not None:
            _live_number(level, "send level", 0, 1)
            if not enabled:
                raise _ClientError("Send level requires an enabled route")
        active = bool(mixer.getRouteSendActive(i, dst))
        before_level = round(mixer.getRouteToLevel(i, dst), 7) if active else None
        matched = active == enabled and (
            level is None or (before_level is not None and abs(before_level - level) <= 0.00015))
        if p.get("apply") and not matched:
            _live_check_edit()
            if active != enabled:
                mixer.setRouteTo(i, dst, int(enabled))
            if level is not None and mixer.getRouteSendActive(i, dst):
                mixer.setRouteToLevel(i, dst, level)
            mixer.afterRoutingChanged()
        return {"value": {"enabled": active, "normalized": before_level}, "matched": matched}

    if action == "mixer_slot_mix":
        slot = _live_number(p.get("slot"), "slot", 0, 9, True)
        if not plugins.isValid(i, slot, True):
            raise _ClientError("Mixer slot is empty")
        value = _live_number(value, "slot mix", 0, 1)
        return _live_apply_value(p, lambda: round(mixer.getPluginMixLevel(i, slot), 7),
                                 lambda x: mixer.setPluginMixLevel(i, slot, x, pickup), value, 0.00015)

    if action in ("mixer_pan", "channel_pan", "mixer_stereo"):
        value = _live_number(value, control, -1, 1)
        if action == "channel_pan":
            read = lambda: round(channels.getChannelPan(i, True), 7)
            write = lambda x: channels.setChannelPan(i, x, pickup, True)
        elif action == "mixer_pan":
            read = lambda: round(mixer.getTrackPan(i), 7)
            write = lambda x: mixer.setTrackPan(i, x, pickup)
        else:
            read = lambda: round(mixer.getTrackStereoSep(i), 7)
            write = lambda x: mixer.setTrackStereoSep(i, x, pickup)
        return _live_apply_value(p, read, write, value, 0.00015)

    if action == "channel_mute":
        read = lambda: bool(channels.isChannelMuted(i, True))
        write = lambda x: channels.muteChannel(i, int(x), True)
    elif action == "channel_solo":
        read = lambda: bool(channels.isChannelSolo(i, True))
        write = lambda x: channels.soloChannel(i, int(x), True)
    elif action == "mixer_mute":
        read = lambda: bool(mixer.isTrackMuted(i))
        write = lambda x: mixer.muteTrack(i, int(x))
    elif action == "mixer_solo":
        read = lambda: bool(mixer.isTrackSolo(i))
        write = lambda x: mixer.soloTrack(i, int(x))
    elif action == "mixer_fx":
        read = lambda: bool(mixer.isTrackSlotsEnabled(i))
        write = lambda x: mixer.enableTrackSlots(i, int(x))
    elif action == "playlist_mute":
        read = lambda: bool(playlist.isTrackMuted(i))
        write = lambda x: playlist.muteTrack(i, int(x))
    else:
        raise _ClientError("Unknown edit action")
    return _live_apply_value(p, read, write, _live_bool(value, control))


def _live_preflight(p):
    def disabled(index):
        if mixer.isTrackSlotsEnabled(index):
            return None
        count = sum(bool(plugins.isValid(index, slot, True)) for slot in range(10))
        if count:
            return {"index": index, "name": _live_clip(mixer.getTrackName(index), 100),
                    "loaded_effects": count}
        return None

    return _live_page(p, 0, _live_bounds("mixer")[1], disabled, 32,
                      project_token=_project_token(),
                      visible_channels=channels.channelCount(), all_channels=channels.channelCount(True))


def _live_new_pattern(p):
    _live_check_edit(stopped=True)
    name = _live_str(p.get("name"), "pattern name", 208)
    index = max(_live_patterns()) + 1
    # Appending avoids renaming an existing default (but intentionally empty) pattern.
    if index > patterns.patternMax() or not patterns.isPatternDefault(index):
        raise _ClientError("Could not find a fresh pattern index at the end of the project")
    patterns.jumpToPattern(index)
    if patterns.patternNumber() != index:
        raise _ClientError("FL did not select the new pattern; inspect the pattern picker")
    patterns.setPatternName(index, name)
    return {"index": index}


def _live_add_marker(p):
    ticks = _live_number(p.get("ticks"), "ticks", 1, 2147483647, True)
    name = _live_str(p.get("name"), "marker name", 208)
    if p.get("apply"):
        _live_check_edit(stopped=True)
        arrangement.addAutoTimeMarker(ticks, name)
        return {"requested_tick": ticks}
    return {"name_count": sum(arrangement.getMarkerName(i) == name for i in range(256))}


def _live_steps(p):
    channel = _live_index("channel", p.get("channel"))
    current = patterns.patternNumber()
    values = p.get("values")
    notes = p.get("notes")
    if values is not None or notes is not None:
        if type(p.get("pattern")) is not int:
            raise _ClientError("Step edits require the selected pattern index")
        if values is not None and notes is not None:
            raise _ClientError("Use separate requests for step states and note properties")
    if "pattern" in p and current != p["pattern"]:
        raise _ClientError("Select the requested pattern before editing its step grid",
                           code="pattern_changed")
    if channels.getChannelType(channel, True) in (4, 5):
        raise _ClientError("Audio and automation clip channels have no note grid")
    length = max(general.getRecPPB() * 4 // general.getRecPPQ(),
                 patterns.getPatternLength(current))
    start = _live_number(p.get("start", 0), "start step", 0, 511, True)
    count = _live_number(p.get("count", 16), "step count", 1, min(16, 512 - start), True)
    end = start + count
    if values is not None:
        _live_check_edit()
        if not isinstance(values, list) or len(values) != count:
            raise _ClientError("Step edit must include one state per step")
        for value in values:
            _live_bool(value, "step state")
        for step, value in enumerate(values, start):
            if bool(channels.getGridBit(channel, step, True)) != value:
                channels.setGridBit(channel, step, int(value), True)
    if notes is not None:
        _live_check_edit()
        if not isinstance(notes, list) or len(notes) != count or count > 8:
            raise _ClientError("Supply pitch or velocity for each of up to eight steps")
        for step, note in enumerate(notes, start):
            if (not isinstance(note, dict) or not note or note.keys() - {"pitch", "velocity"}
                    or not channels.getGridBit(channel, step, True)):
                raise _ClientError("Pitch and velocity require an active step at index %d" % step)
            for key, value in note.items():
                _live_number(value, key, 0 if key == "pitch" else 1, 127, True)
        for step, note in enumerate(notes, start):
            for key, value in note.items():
                parameter = midi.pPitch if key == "pitch" else midi.pVelocity
                if channels.getCurrentStepParam(channel, step, parameter, True) != value:
                    channels.setStepParameterByIndex(channel, current, step, parameter, value, True)
    out = {"channel": channel, "pattern": current, "length_steps": length, "start": start,
           "steps": [bool(channels.getGridBit(channel, i, True)) for i in range(start, end)]}
    if p.get("include_notes"):
        if count > 8:
            raise _ClientError("Read up to eight pitched steps per page")
        out["notes"] = [
            {"pitch": channels.getCurrentStepParam(channel, i, midi.pPitch, True),
             "velocity": channels.getCurrentStepParam(channel, i, midi.pVelocity, True)}
            if enabled else None for i, enabled in enumerate(out["steps"], start)
        ]
    return out


_HANDLERS.update({
    "live_state": _live_state, "live_transport": _live_transport,
    "live_list": _live_list, "live_get": _live_get, "live_effects": _live_effects,
    "live_params": _live_params, "live_parameter": _live_parameter,
    "live_param_write": _live_param_write, "live_routes": _live_routes,
    "live_edit": _live_edit, "live_preflight": _live_preflight,
    "live_new_pattern": _live_new_pattern, "live_add_marker": _live_add_marker,
    "live_steps": _live_steps,
})
