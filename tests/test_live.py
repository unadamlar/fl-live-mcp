import json
import math
import runpy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from fl_live import live


class ControllerError(Exception):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


def controller(**modules):
    globals_ = {
        "_HANDLERS": {}, "_ClientError": ControllerError, "PROTOCOL_VERSION": 2,
        "_project_token": lambda: "project:test", "_project_loading": False,
        "json": json, "math": math, "midi": SimpleNamespace(PIM_None=0, pPitch=0, pVelocity=1),
        "_is_recording": lambda: False, "_is_playing": lambda: False,
        "general": SimpleNamespace(safeToEdit=lambda: True, getRecPPB=lambda: 192, getRecPPQ=lambda: 48),
    }
    globals_.update(modules)
    path = Path(__file__).parents[1] / "controller" / "live.py"
    return runpy.run_path(str(path), init_globals=globals_)["_HANDLERS"]


def test_param_edits_use_pickup_before_global_flag():
    plugin = Mock()
    plugin.getPluginName.return_value = "Kontakt 7"
    plugin.getParamCount.return_value = 10
    plugin.getParamName.return_value = "Volume"
    plugin.getParamValue.return_value = 0.3
    bus = controller(plugins=plugin, channels=SimpleNamespace(channelCount=lambda global_: 5))
    data = {"index": 4, "parameter": 2, "normalized": 0.6, "expected_value": 0.3}
    assert bus["live_param_write"](data) == {"wrote": True}
    plugin.setParamValue.assert_called_once_with(0.6, 2, 4, -1, 0, True)
    plugin.reset_mock()
    with pytest.raises(ControllerError, match="value changed"):
        bus["live_param_write"](dict(data, expected_value=0.1))
    plugin.setParamValue.assert_not_called()


def test_param_page_can_skip_empty_and_stays_within_wire_budget():
    plugin = Mock()
    plugin.getPluginName.return_value = "Big Plugin™"
    plugin.getParamCount.return_value = 400
    plugin.getParamName.side_effect = lambda param, *_: "超" * 100 if param >= 96 else ""
    plugin.getParamValue.return_value = 0.5
    plugin.getParamValueString.return_value = "合" * 100
    bus = controller(plugins=plugin, channels=SimpleNamespace(channelCount=lambda global_: 5))
    first = bus["live_params"]({"index": 4, "slot": -1, "start": 0})
    assert first["items"] == [] and first["next_start"] == 40
    second = bus["live_params"]({"index": 4, "slot": -1, "start": 96, "limit": 16})
    serialized = json.dumps({"v": 2, "ok": True, "data": second}, separators=(",", ":"))
    assert [item["parameter"] for item in second["items"]] == list(range(96, second["next_start"]))
    assert len(second["items"]) >= 1 and len(serialized) <= 575
    plugin.getParamCount.assert_called_with(4, -1, True)


def test_dB_match_uses_nonlinear_fader_readback():
    level = {0: 0.8, 1: 0.8}
    mixer = SimpleNamespace(
        getTrackCount=lambda: 1,
        getTrackVolume=lambda i, mode=0: (60 * math.log10(level[i] / 0.8)
                                          if mode else level[i]),
        setTrackVolume=lambda i, x, pickup: level.__setitem__(i, x),
    )
    bus = controller(mixer=mixer)
    edit = {"action": "mixer_db", "index": 1, "value": -6.0}
    assert bus["live_edit"](dict(edit, apply=True))["value"] == 0.0
    assert bus["live_edit"](edit)["matched"]
    assert abs(level[1] - 0.8 * 10 ** (-6 / 60)) < 0.002
    assert level[0] == 0.8
    original = level[1]
    with pytest.raises(ControllerError, match="out of range"):
        bus["live_edit"](dict(edit, value=12, apply=True))
    assert level[1] == pytest.approx(original, abs=1e-7)


def test_playlist_guard_preflights_without_renaming():
    playlist = Mock()
    playlist.trackCount.return_value = 10
    bus = controller(playlist=playlist)
    with pytest.raises(ControllerError, match="linked"):
        bus["live_edit"]({"action": "playlist_name", "index": 1, "value": "new", "preflight": True})
    playlist.setTrackName.assert_not_called()


def test_step_notes_write_global_channel_and_respect_pattern():
    channels = Mock()
    channels.channelCount.return_value = 7
    channels.getChannelType.return_value = 0
    channels.getGridBit.return_value = True
    channels.getCurrentStepParam.side_effect = lambda ch, step, key, global_: 60 if key == 0 else 100
    patterns = SimpleNamespace(patternNumber=lambda: 4, getPatternLength=lambda p: 32)
    bus = controller(channels=channels, patterns=patterns)
    edits = {"channel": 6, "pattern": 4, "start": 5, "count": 1,
             "notes": [{"pitch": 65, "velocity": 114}]}
    bus["live_steps"](edits)
    assert channels.setStepParameterByIndex.call_args_list == [
        call(6, 4, 5, 0, 65, True), call(6, 4, 5, 1, 114, True),
    ]
    channels.reset_mock()
    with pytest.raises(ControllerError, match="Select the requested pattern"):
        bus["live_steps"](dict(edits, pattern=3))
    channels.setStepParameterByIndex.assert_not_called()


def test_batch_stops_on_failed_readback(monkeypatch):
    commands = []

    def fake_call(command, params):
        commands.append((command, params))
        return {"value": 2, "matched": False}

    monkeypatch.setattr(live, "call", fake_call)
    monkeypatch.setattr(live.time, "sleep", lambda delay: None)
    a = {"action": "mixer_pan", "index": 1, "value": 0.5}
    b = {"action": "mixer_pan", "index": 2, "value": 0.5}
    result = live._run_batch([a, b], "token")
    assert result["phase"] == "readback" and result["failed_at"] == 0
    assert [params["index"] for _, params in commands if params.get("apply")] == [1]
    assert all(params["_project_token"] == "token" for _, params in commands)


def test_display_match_and_compound_unit():
    assert live._display_value("−4.4dB 0.60") == (-4.4, "db", 1.0)
    assert live._display_value("3.2 kHz") == (3200.0, "hz", 1000.0)
    assert live._display_value("45% merged") == (-45.0, "% stereo", -1.0)
    assert live._display_value("3:1") == (3.0, "ratio", 1.0)
    assert live._display_value("1/4") is None
    outcome = live._find_display(
        lambda value: {"display": f"{value * 10:.2f} kHz", "normalized": value},
        {"display": "1.5 kHz"}, "700 Hz", 15,
    )
    assert abs(outcome["normalized"] - 0.07) <= 0.002


def test_display_failure_restores_original_parameter(monkeypatch):
    value = 0.8
    calls = []

    def bridge(command, params):
        nonlocal value
        calls.append(command)
        if command == "live_param_write":
            assert params["expected_value"] == value
            value = params["normalized"]
            return {"wrote": True}
        assert command == "live_parameter"
        return {"normalized": value, "project_token": "token", "parameter": 1,
                "plugin": "EQ", "total": 2, "name": "Frequency",
                "display": f"{value * 1000:.0f} Hz"}

    monkeypatch.setattr(live, "call", bridge)
    monkeypatch.setattr(live.time, "sleep", lambda delay: None)
    result = live._set_parameter(3, 0, 1, None, "20 kHz", None, "token")
    assert not result["verified"] and result["original_value_restored"]
    assert value == 0.8 and "live_param_write" in calls


def test_named_parameter_rejects_duplicate_across_pages(monkeypatch):
    def fake_call(command, params):
        assert command == "live_params"
        return {"items": [{"parameter": params["start"]}],
                "next_start": 100 if not params["start"] else None}

    monkeypatch.setattr(live, "call", fake_call)
    with pytest.raises(ValueError, match="ambiguous"):
        live._parameter(13, -1, "Volume", "token")


def test_sparse_pattern_ids_are_addressable_and_append_is_safe():
    patterns = Mock()
    patterns.patternCount.return_value = 1
    patterns.patternMax.return_value = 999
    patterns.patternNumber.return_value = 1
    patterns.isPatternDefault.side_effect = lambda i: i != 99
    patterns.getPatternName.side_effect = lambda i: "Drums" if i == 99 else "Pattern 1"
    patterns.getPatternLength.return_value = 32
    patterns.jumpToPattern.side_effect = lambda i: setattr(patterns.patternNumber, "return_value", i)
    bus = controller(patterns=patterns)
    page = bus["live_list"]({"kind": "pattern"})
    assert [row["index"] for row in page["items"]] == [1, 99]
    assert bus["live_get"]({"kind": "pattern", "index": 99})["name"] == "Drums"
    assert bus["live_new_pattern"]({"name": "Next"})["index"] == 100
    patterns.setPatternName.assert_called_once_with(100, "Next")
