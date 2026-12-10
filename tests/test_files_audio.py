import json
import math
import shutil
import struct
import wave
from pathlib import Path

import pytest

from fl_live import files_ab
from fl_live.files_ab import add_ab_entry
from fl_live.files_audio import (
    ABVersion,
    AudioWindow,
    StemPair,
    measure_audio,
    plan_reference_match,
    prepare_ab_entry,
)

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="FFmpeg audio tools required",
)


def _tone(path: Path, amplitude: float) -> None:
    with wave.open(str(path), "wb") as file:
        file.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
        samples = (
            round(32767 * amplitude * math.sin(2 * math.pi * 1000 * i / 48000))
            for i in range(48000)
        )
        file.writeframes(b"".join(struct.pack("<h", sample) for sample in samples))


@pytest.fixture
def renders(tmp_path):
    a, b = tmp_path / "Quiet render.wav", tmp_path / "Loud render.wav"
    _tone(a, 0.2)
    _tone(b, 0.4)
    return [ABVersion(label="Quiet", path=str(a)), ABVersion(label="Loud", path=str(b))]


def test_meter_and_reference_match(renders):
    a, b = (entry.path for entry in renders)
    stats = measure_audio(a, AudioWindow(start_s=0.1, end_s=0.8))
    assert stats["duration_s"] == 1
    assert stats["measured_range_s"] == [0.1, 0.8]
    assert stats["sample_peak_dbfs"] == pytest.approx(-14, abs=0.1)
    assert stats["true_peak_dbtp"] == pytest.approx(-14, abs=0.1)
    pairs = [StemPair(name="Guitar", candidate=a, reference=b)]
    result = plan_reference_match(pairs)["pairs"][0]
    assert result["gain_db"] == pytest.approx(6, abs=0.15)
    assert result["status"] == "target reachable"
    capped = plan_reference_match(pairs, ceiling_dbtp=-10)["pairs"][0]
    assert capped["gain_db"] == pytest.approx(4, abs=0.1)
    assert capped["status"] == "peak capped"


def test_silence_and_short_stats(tmp_path, renders):
    path = tmp_path / "silent.wav"
    _tone(path, 0.0)
    stats = measure_audio(str(path))
    assert stats["integrated_lufs"] is None
    assert stats["true_peak_dbtp"] is None
    assert (
        measure_audio(renders[0].path, AudioWindow(end_s=0.25))["integrated_lufs"]
        is None
    )
    with pytest.raises(ValueError, match="outside"):
        measure_audio(renders[0].path, AudioWindow(end_s=2))


def test_prepare_and_publish_player_entry(tmp_path, renders):
    player = tmp_path / "AB test"
    player.mkdir()
    index = player / "tracks.js"
    version = {"label": "Earlier", "lufs": -6.5, "src": "Earlier.wav"}
    old_entry = {"name": "Existing", "old": version, "neu": version}
    old_demo = {"name": "Single render", "versions": [version]}
    index.write_text(
        "// current comparisons\nwindow.AB_PAIRS = "
        + json.dumps([old_entry, old_demo])
        + ";\n"
    )
    entry = prepare_ab_entry(
        "Testing", str(player), renders, duration_s=0.8, served_root=str(tmp_path)
    )
    assert entry["versions"][0]["src"] == "../Quiet render.wav"
    assert "Testing" not in index.read_text()
    result = add_ab_entry(
        str(index), "Testing", renders, duration_s=0.8, served_root=str(tmp_path)
    )
    assert result["entry"] == entry
    assert files_ab._index_entries(index.read_text())[1] == [entry, old_entry, old_demo]
    assert json.dumps(old_entry) in index.read_text()
    before = index.read_bytes()
    with pytest.raises(ValueError, match="Duplicate"):
        add_ab_entry(str(index), "testing", renders)
    assert index.read_bytes() == before


def test_reject_invalid_or_concurrently_modified_index(tmp_path, renders, monkeypatch):
    index = tmp_path / "tracks.js"
    index.write_text("window.AB_PAIRS = []; alert('unexpected');")
    with pytest.raises(ValueError, match="Unexpected"):
        add_ab_entry(str(index), "Testing", renders)
    index.write_text("window.AB_PAIRS = [];\n")

    def concurrent_write(*args):
        index.write_text("// someone's edit\nwindow.AB_PAIRS = [];\n")
        return {"name": "Testing"}

    monkeypatch.setattr(files_ab, "prepare_ab_entry", concurrent_write)
    with pytest.raises(RuntimeError, match="changed"):
        add_ab_entry(str(index), "Testing", renders)
    assert index.read_text() == "// someone's edit\nwindow.AB_PAIRS = [];\n"
    assert not list(tmp_path.glob(".ab-entry-*"))
