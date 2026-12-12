import struct

import pytest
from flpkit.formats.notes import NOTE_STRUCT

from fl_live.score import NoteReplacement, _patched, _records, _revision


def fixture():
    rows = [
        (0, 3, 0, 48, 60, 2, 120, 0, 62, 1, 41, 101, 80, 31),
        (96, 7, 0, 24, 62, 4, 121, 1, 64, 2, 43, 102, 82, 33),
    ]
    payload = b"".join(NOTE_STRUCT.pack(*row) for row in rows)
    events = bytes([224, len(payload)]) + payload + bytes([1, 7])
    header = struct.pack("<4sIHHH4sI", b"FLhd", 6, 16, 1, 48, b"FLdt", len(events))
    return header + events


def test_replacement_retains_unedited_properties_and_events():
    original = fixture()
    edited = _patched(original, 48, [NoteReplacement(index=0, pitch=71, tick=144)])
    rows, offset = _records(original, 48)
    after, _ = _records(edited, 48)
    expected = list(rows[0])
    expected[0], expected[4] = 144, 71
    assert after == [tuple(expected), rows[1]]
    assert original[:offset] == edited[:offset]
    assert original[offset + NOTE_STRUCT.size :] == edited[offset + NOTE_STRUCT.size :]
    assert _patched(original, 48, [NoteReplacement(index=0, pitch=60)]) == original


@pytest.mark.parametrize(
    "edits",
    [
        [NoteReplacement(index=0)],
        [NoteReplacement(index=3, duration=12)],
        [NoteReplacement(index=0, tick=0), NoteReplacement(index=0, pitch=60)],
        [NoteReplacement(index=0, tick=1_000_000)],
    ],
)
def test_invalid_replacements(edits):
    with pytest.raises(ValueError):
        _patched(fixture(), 48, edits)


def test_score_validation_and_scope():
    data = fixture()
    with pytest.raises(ValueError):
        _records(data + b"x", 48)
    with pytest.raises(ValueError):
        _records(data, 96)
    address = {"channel": 1, "pattern": 2, "_project_token": "session"}
    revision = _revision(data, address)
    for change in ({"channel": 0}, {"pattern": 1}, {"_project_token": "new"}):
        assert _revision(data, address | change) != revision


def test_inverse_handles_reordered_identical_notes():
    from fl_live.score import _inverse

    original, _ = _records(fixture(), 48)
    first, second = original
    third = (192, *first[1:])
    edits = [NoteReplacement(index=0, tick=144), NoteReplacement(index=2, tick=144)]
    changed = (144, *first[1:])
    result = _inverse(
        [first, second, third],
        [changed, second, changed],
        [second, changed, changed],
        edits,
    )
    assert {e.index for e in result} == {1, 2}
    assert {e.tick for e in result} == {0, 192}


def test_score_receipt_checks_project_and_history_before_opening_editor(
    monkeypatch, tmp_path
):
    import json

    from fl_live import score

    path = tmp_path / "receipt"
    path.write_text(json.dumps({"id": "one", "project": "A", "history": {"pos": 1}}))
    monkeypatch.setattr(score, "_receipt_file", lambda: path)
    monkeypatch.setattr(score, "call", lambda *a: {"pos": 2})
    with pytest.raises(ValueError, match="matching"):
        score.fl_rollback_piano_notes("B", "one")
    with pytest.raises(ValueError, match="history"):
        score.fl_rollback_piano_notes("A", "one")
    assert path.exists()
