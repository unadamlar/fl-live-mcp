import struct
from types import SimpleNamespace

import pytest

from fl_live import crossfade
from fl_live.files_flp import AUDIO_KIND
from fl_live.playlist_records import Instance


def pair(monkeypatch):
    header = SimpleNamespace(fl_version="26.2.1.5875", tempo=130)
    sample = SimpleNamespace(is_automation=False, kind=AUDIO_KIND)
    image = SimpleNamespace(project=header, ppq=96, channels={4: sample}, rows={})
    for i, tick, offset in [(5, 48, 44), (8, 96, 36)]:
        raw = bytearray(88)
        struct.pack_into("<IHHIHH", raw, 0, tick, 20480, 4, 526, 494, 0)
        struct.pack_into("<f", raw, offset, 2298.0769)
        image.rows[0, i] = Instance(0, i, bytes(raw), False)
    monkeypatch.setattr(crossfade, "selected_arrangement", lambda image: 0)
    monkeypatch.setattr(crossfade, "records", lambda image: image.rows)
    return image, [r.described() for r in image.rows.values()]


@pytest.mark.parametrize("index", [0, 1])
def test_pair_requires_exact_neighbour_fade_and_nothing_else(monkeypatch, index):
    image, lane = pair(monkeypatch)
    removal = crossfade.plan(image, lane[index], lane)
    assert removal.milliseconds == pytest.approx(2298.077)
    expected = bytes(88)
    assert removal.survivor[36:] == expected[36:]
    delta = {
        "selected_before": 0,
        "selected_after": 0,
        "source_data_changed": False,
        "reordered_stacks": [],
        "changes": [
            {"action": "delete", "before": lane[index]},
            {"action": "modify", "before": lane[1 - index]},
        ],
    }
    assert not crossfade.verify(removal, image, delta)
    key = 0, removal.neighbour
    image.rows[key] = Instance(*key, removal.survivor, False)
    assert crossfade.verify(removal, image, delta)
    assert not crossfade.verify(removal, image, delta | {"source_data_changed": True})
    image.rows[key] = Instance(*key, removal.survivor[:-1] + b"1", False)
    assert not crossfade.verify(removal, image, delta)


def test_refuse_custom_fades_and_ambiguous_pairs(monkeypatch):
    image, lane = pair(monkeypatch)
    image.project.tempo = 120
    with pytest.raises(ValueError, match="lengths"):
        crossfade.plan(image, lane[0], lane)
    with pytest.raises(ValueError, match="exactly two"):
        crossfade.plan(image, lane[0], lane + lane)
