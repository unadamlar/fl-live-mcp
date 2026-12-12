import struct
import wave
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from fl_live import windows


def _pcm(path):
    with wave.open(str(path), "wb") as file:
        file.setparams((2, 2, 48000, 0, "NONE", "not compressed"))
        file.writeframes(b"\x00\x01\x00\x01" * 480)


def test_verifies_complete_wave(tmp_path):
    path = tmp_path / "example.wav"
    _pcm(path)
    info = windows._wave_info(path)
    assert info["duration_seconds"] == 0.01
    assert info["channels"] == 2
    assert info["sample_rate"] == 48000
    path.write_bytes(path.read_bytes()[:-4])
    with pytest.raises(ValueError, match="Incomplete WAVE"):
        windows._wave_info(path)


def test_recognizes_flp_only_after_project_data_is_written(tmp_path):
    path = tmp_path / "session.flp"
    header = (
        b"FLhd" + struct.pack("<I", 6) + b"\x00" * 6 + b"FLdt" + struct.pack("<I", 3)
    )
    path.write_bytes(header)
    assert not windows._is_flp(path)
    path.write_bytes(header + b"\x01\x02\x03")
    assert windows._is_flp(path)


def test_checks_selected_menu_label_before_confirmation():
    image = Image.new("RGB", (340, 140), (186, 194, 199))
    ImageDraw.Draw(image).rectangle((1, 45, 338, 68), fill=(92, 106, 115))
    save = windows._Word("Save", 22, 52, 29, 11, 92)
    as_ = windows._Word("as...", 54, 53, 26, 10, 92)
    shortcut = windows._Word("Shift+Ctrl+S", 200, 52, 67, 11, 92)
    assert windows._menu_label([save, as_, shortcut]) == "Save as..."
    assert windows._selected_row(image, [save, as_, shortcut])
    assert not windows._selected_row(image, [windows._Word("Save", 22, 25, 29, 11, 92)])


def test_refuses_existing_destination_before_window_operation(tmp_path):
    path = tmp_path / "existing.wav"
    path.write_bytes(b"keep")
    with pytest.raises(FileExistsError):
        windows._output_path(str(path), ".wav")
    assert path.read_bytes() == b"keep"


def test_refuses_symlink_destination_even_when_target_missing(tmp_path):
    path = tmp_path / "existing.flp"
    path.symlink_to(tmp_path / "missing.flp")
    with pytest.raises(FileExistsError):
        windows._output_path(str(path), ".flp")


@pytest.mark.parametrize("initial_mode", ["song", "pattern"])
def test_live_render_validates_then_publishes_mix_and_stems(
    tmp_path, monkeypatch, initial_mode
):
    calls = []
    transport_calls = []
    ready_modes = iter([initial_mode, "song"])
    reported_modes = iter(["song", "pattern"])

    def export(session, stage_file, split, timeout):
        calls.append((stage_file, split))
        path = (
            stage_file.with_name(f"{stage_file.stem}_Drums.wav")
            if split
            else stage_file
        )
        _pcm(path)
        return [path]

    def transport_call(command, arguments):
        transport_calls.append((command, arguments))
        return {"mode": "song" if command == "live_transport" else next(reported_modes)}

    monkeypatch.setattr(
        windows, "_require_idle_project", lambda: {"mode": next(ready_modes)}
    )
    monkeypatch.setattr(windows, "call", transport_call)
    monkeypatch.setattr(windows, "_wine_path", str)
    monkeypatch.setattr(windows._WindowSession, "connect", lambda: None)
    monkeypatch.setattr(windows, "_render_to_staging", export)
    path = tmp_path / "Rendered.wav"
    result = windows.fl_render_wav(str(path), split_tracks=True)
    assert [split for _, split in calls] == [False, True]
    assert result["mix"]["path"] == str(path)
    assert Path(result["stems"][0]["path"]).name == "Rendered_Drums.wav"
    assert "transport_warning" not in result
    expected_calls = (
        [
            ("live_transport", {"action": "mode", "value": "pattern"}),
            ("live_state", {}),
            ("live_state", {}),
        ]
        if initial_mode == "pattern"
        else []
    )
    assert transport_calls == expected_calls
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "Rendered.wav",
        "Rendered_Drums.wav",
    ]


def test_locked_desktop_blank_menu_stops_before_click(monkeypatch):
    from unittest.mock import Mock

    session = Mock()
    session.count_popups.return_value = 0
    session.capture.return_value = Image.new("RGB", (439, 50))
    monkeypatch.setattr(windows, "_kde_screen_locked", lambda: True)
    with pytest.raises(RuntimeError, match="KDE desktop is locked"):
        windows._open_menu(session, "File")
    session.point.assert_not_called()
