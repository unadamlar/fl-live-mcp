import runpy
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from fl_live import notes


class Score:
    def __init__(self):
        self.PPQ = 48
        self.notes = []

    @property
    def noteCount(self):
        return len(self.notes)

    def getNote(self, index):
        return self.notes[index]

    def addNote(self, note):
        self.notes.append(note)


def test_piano_script_verifies_polyphony_and_repeated_fl_evaluation(tmp_path, monkeypatch):
    score = Score()
    existing = SimpleNamespace(number=48, time=10, length=23, velocity=77 / 127)
    score.addNote(existing)
    display = Mock()
    monkeypatch.setitem(sys.modules, "flpianoroll", SimpleNamespace(
        Note=SimpleNamespace, score=score, Utils=SimpleNamespace(ShowMessage=display),
    ))
    job = "BASS TONE COLD WAVE"
    piano = [
        notes.PianoNote(pitch=60, tick=16, duration=20, velocity=110),
        notes.PianoNote(pitch=64, tick=16, duration=30, velocity=90),
        notes.PianoNote(pitch=67, tick=16, duration=40, velocity=103),
    ]
    script = tmp_path / "piano.pyscript"
    script.write_text(notes._render(piano, 48, job), encoding="ascii")
    runpy.run_path(str(script))
    assert notes._parse_result(display.call_args.args[0], job) == {
        "script_status": "verified", "notes_before": 1, "notes_after": 4,
    }
    assert score.notes[0] is existing
    assert [(n.number, n.time, n.length, round(n.velocity * 127)) for n in score.notes[1:]] == [
        (60, 16, 20, 110), (64, 16, 30, 90), (67, 16, 40, 103),
    ]
    runpy.run_path(str(script))
    assert notes._parse_result(display.call_args.args[0], job)["notes_before"] == 4
    assert score.noteCount == 4


def test_piano_script_blocks_when_ppq_changes(tmp_path, monkeypatch):
    score = Score()
    display = Mock()
    monkeypatch.setitem(sys.modules, "flpianoroll", SimpleNamespace(
        Note=SimpleNamespace, score=score, Utils=SimpleNamespace(ShowMessage=display),
    ))
    job = "BASS TONE COLD WAVE"
    script = tmp_path / "piano.pyscript"
    script.write_text(notes._render([notes.PianoNote(pitch=90, tick=0, duration=10)], 96, job))
    runpy.run_path(str(script))
    assert score.noteCount == 0
    assert notes._parse_result(display.call_args.args[0], job)["script_status"] == "blocked"


def test_note_end_and_result_nonce_validation():
    with pytest.raises(ValueError, match="Note end"):
        notes._render([notes.PianoNote(pitch=60, tick=999999, duration=10)], 48, "BASS TONE COLD WAVE")
    with pytest.raises(ValueError, match="matching"):
        notes._parse_result("OTHERJOB VERIFIED BEFORE 0 AFTER 3", "BASS TONE COLD WAVE")
    assert notes._parse_result("BASS TONE\nCOLD WAVE\nVERIFIED\nBEFORE3\nAFTER4",
                               "BASS TONE COLD WAVE")["notes_after"] == 4
    with pytest.raises(ValueError, match="note counts"):
        notes._parse_result("BASS TONE COLD WAVE VERIFIED BEFORE 0 AFTER40x", "BASS TONE COLD WAVE")


def test_report_drains_two_verified_evaluations(monkeypatch):
    reports = ["BASS TONE COLD WAVE VERIFIED BEFORE 0 AFTER 3", "BASS TONE COLD WAVE VERIFIED BEFORE 3 AFTER 3"]
    active = iter([b"1", b"1", b"0", b"0"])

    def native(session, action):
        assert action in ("close-result", "result-present")
        return next(active) if action == "result-present" else b""

    monkeypatch.setattr(notes, "_native", native)
    monkeypatch.setattr(notes, "_capture", lambda *args: object())
    monkeypatch.setattr(notes, "_ocr_text", lambda *args: reports.pop(0))
    monkeypatch.setattr(notes.time, "sleep", lambda seconds: None)
    assert notes._read_result(object(), "BASS TONE COLD WAVE") == {
        "script_status": "verified", "notes_before": 0, "notes_after": 3,
    }


def test_existing_named_script_is_preserved(monkeypatch, tmp_path):
    path = tmp_path / "Zebra Notes.pyscript"
    path.write_text("custom script")
    monkeypatch.setattr(notes, "_script_path", lambda: path)
    monkeypatch.setattr(notes.win._WindowSession, "connect", lambda: None)
    monkeypatch.setattr(notes, "_scope", lambda *args, **kwargs: {"channel_name": "Drums"})
    monkeypatch.setattr(notes, "call", lambda *args: {"project_token": "job", "ppq": 48})
    piano = [notes.PianoNote(pitch=60, tick=0, duration=10)]
    with pytest.raises(FileExistsError, match="existing Piano Roll script"):
        notes.fl_ensure_piano_notes(0, 1, piano)
    assert path.read_text() == "custom script"
