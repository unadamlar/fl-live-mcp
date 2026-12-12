import ast

import pytest

import install_controller
from fl_live import bridge, recall, studio


def test_install_round_trip_and_tamper_guard():
    base = b"# disposable controller\n_HANDLERS={}\n"
    built = install_controller.build(base, test=True)
    assert install_controller.build(built, test=True) == built
    assert install_controller.build(built, remove=True) == base
    with pytest.raises(ValueError, match="modified"):
        install_controller.build(built + b"# user edit", remove=True)
    with pytest.raises(ValueError, match="Unexpected"):
        install_controller.build(base)
    tree = ast.parse(built)
    assert not any(
        isinstance(n, ast.Call) and getattr(n.func, "id", "") in {"eval", "exec"}
        for n in ast.walk(tree)
    )


def test_lock_and_pin(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    requests = []

    def mock(cmd, params, timeout):
        requests.append((cmd, params))
        return {"project_token": "A"}

    monkeypatch.setattr(bridge, "_send", mock)
    with bridge.operation():
        with pytest.raises(RuntimeError, match="running"), bridge.operation():
            pass
        bridge.call("one")
        bridge.call("two")
        with pytest.raises(RuntimeError, match="changed"):
            bridge.call("three", {"_project_token": "B"})
    assert requests == [
        ("get_project_state", {}),
        ("one", {"_project_token": "A"}),
        ("two", {"_project_token": "A"}),
    ]


def test_timeout_never_replays(monkeypatch):
    sent = []

    def fail(request, timeout):
        sent.append(request)
        return {"ok": False, "error": "timeout"}

    monkeypatch.setattr(bridge, "rpc", fail)
    with pytest.raises(RuntimeError, match="Inspect"):
        bridge.call("write")
    assert len(sent) == 1
    with pytest.raises(ValueError, match="large"):
        bridge.call("write", {"name": "ä" * 2000})
    assert len(sent) == 1


def test_status_closed(monkeypatch):
    monkeypatch.setattr(bridge, "rpc", lambda *a: {"alive": False})
    assert not bridge.fl_status()["ready"]


def test_catalog(tmp_path, monkeypatch):
    monkeypatch.setattr(studio, "_db", lambda: tmp_path)
    path = tmp_path / "Generators/Fruity/3x Osc.fst"
    path.parent.mkdir(parents=True)
    path.touch()
    assert studio.fl_catalog("osc")["presets"] == ["Generators/Fruity/3x Osc.fst"]
    assert studio.fl_catalog(kind="Effects")["total"] == 0


def test_save_refuses_stale_token(monkeypatch):
    calls = []

    def fake(cmd, params):
        calls.append(cmd)
        return {"project_token": "other"}

    monkeypatch.setattr(studio, "call", fake)
    with pytest.raises(ValueError):
        studio.fl_save_current("original")
    assert calls == ["studio_session"]


def test_snapshot_preview_and_identity(monkeypatch):
    row = dict(name="Lead", volume={"normalized": 0.7}, pan=0.2, mute=False)

    def fake(cmd, params):
        if cmd == "live_get":
            return row
        return dict(project_token="test", playing=False, recording=False)

    monkeypatch.setattr(recall, "call", fake)
    result = recall.fl_mix_snapshot(mixers=[3])
    snap = recall.Snapshot.model_validate(result)
    row["pan"] = 0
    assert recall.fl_restore_mix(snap)["changes"] == [
        dict(action="mixer_pan", index=3, value=0.2)
    ]
    row["name"] = "Different"
    with pytest.raises(ValueError, match="identity"):
        recall.fl_restore_mix(snap, apply=True)


def test_window_identity_rejects_mismatched_prefix(tmp_path, monkeypatch):
    from fl_live import windows

    (tmp_path / "drive_c").mkdir()
    monkeypatch.setattr(windows, "_wine_prefix", lambda: tmp_path)
    monkeypatch.setattr(windows, "call", lambda *a: {"drive_c_inode": -1})
    with pytest.raises(RuntimeError, match="prefix"):
        with windows.bind_window():
            pytest.fail("mismatched window was bound")


def test_inventory():
    import asyncio
    from fl_live.server import build, WINDOW_TOOLS

    tools = asyncio.run(build().list_tools())
    names = {t.name for t in tools}
    assert WINDOW_TOOLS <= names
    assert {
        "fl_status",
        "live_state",
        "fl_build_song_file",
        "fl_restore_mix",
        "fl_measure_audio",
    } <= names
    assert not any("exec" in name for name in names)


def test_conflicting_preset_captions_fail_before_midi(tmp_path, monkeypatch):
    monkeypatch.setattr(studio, "_db", lambda: tmp_path)
    for folder in ("VST", "VST3"):
        path = tmp_path / "Generators" / folder / "Organ.fst"
        path.parent.mkdir(parents=True)
        path.write_text(folder)
    with pytest.raises(ValueError, match="share this caption"):
        studio.fl_insert_plugin("Generators/VST/Organ.fst")


def test_restore_refuses_replaced_parameter(monkeypatch):
    from fl_live import live

    monkeypatch.setattr(
        live,
        "_parameter",
        lambda *a: {"plugin": "other", "name": "Gain", "normalized": 0.5},
    )
    with pytest.raises(ValueError, match="identity"):
        live._set_parameter(
            1, 0, 1, 0.6, None, None, "session", restore_identity=("original", "Gain")
        )


def test_import_keeps_one_durable_copy(tmp_path, monkeypatch):
    monkeypatch.setattr(
        studio, "_db", lambda: tmp_path / "Presets/Plugin database/Installed"
    )
    wav = tmp_path / "input.wav"
    wav.write_bytes(b"RIFF1234WAVEdata")
    dest = studio._stage_audio(wav)
    assert studio._stage_audio(wav) == dest
    assert dest.read_bytes() == wav.read_bytes()
    dest.write_bytes(b"changed")
    with pytest.raises(RuntimeError, match="differs"):
        studio._stage_audio(wav)
    assert dest.read_bytes() == b"changed"


def test_rack_filter_waits_for_all_and_stops_on_lost_focus(monkeypatch):
    from unittest.mock import Mock
    from fl_live import windows

    session = Mock()
    monkeypatch.setattr(windows._WindowSession, "connect", lambda: session)
    monkeypatch.setattr(studio.time, "sleep", lambda _: None)
    hidden = dict(total=52, visible=36, focused=True)
    replies = iter([hidden, dict(hidden, visible=52), dict(hidden, focused=False)])
    monkeypatch.setattr(studio, "call", lambda *a: next(replies))
    assert studio.fl_show_all_channels()["channels"] == 52
    with pytest.raises(RuntimeError, match="lost focus"):
        studio.fl_show_all_channels()
    session.run.assert_called_once_with("rack-previous-group")


def test_save_leaves_warning_to_user(monkeypatch):
    replies = iter(
        [
            dict(project_token="test", dirty=True),
            {},
            dict(focused="Warning", dirty=True),
        ]
    )
    monkeypatch.setattr(studio, "call", lambda *a, **k: next(replies))
    with pytest.raises(RuntimeError, match="Review the dialog"):
        studio.fl_save_current("test")


def test_status_distinguishes_midi_from_window_failure(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    from fl_live import windows

    (tmp_path / "drive_c").mkdir()
    monkeypatch.setattr(windows, "_wine_prefix", lambda: tmp_path)
    monkeypatch.setattr(bridge, "rpc", lambda *a: {"alive": True})
    monkeypatch.setattr(
        bridge, "_send", lambda *a: dict(loading=False, project_token="A")
    )
    status = bridge.fl_status()
    assert status["ready"] and not status["window"]["matched"]
    assert "prefix" in status["window"]["reason"]
    assert "window" not in bridge.fl_status(check_window=False)


def test_different_installed_presets_with_same_caption_stop_before_selection(monkeypatch, tmp_path):
    from unittest.mock import Mock

    monkeypatch.setattr(studio, "_db", lambda: tmp_path)
    for category in ("Effects", "Generators"):
        preset = tmp_path / category / "Fruity" / "Fruity Wrapper.fst"
        preset.parent.mkdir(parents=True)
        preset.write_bytes(category.encode())
    send = Mock()
    monkeypatch.setattr(studio, "call", send)
    with pytest.raises(ValueError, match="share this caption"):
        studio.fl_insert_plugin("Generators/Fruity/Fruity Wrapper.fst")
    send.assert_not_called()
