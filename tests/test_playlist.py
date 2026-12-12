from types import SimpleNamespace

import pytest

from fl_live import playlist


def probe(monkeypatch, ruler, target):
    hints = iter(["old hint", ruler, target])
    monkeypatch.setattr(
        playlist,
        "call",
        lambda _: {
            "hint": next(hints),
            "project_token": "fixture",
            "ppq": 96,
        },
    )
    messages = []
    session = SimpleNamespace(run=lambda *msg: messages.append(msg))
    monkeypatch.setattr(playlist._WindowSession, "connect", lambda: session)
    return messages


def test_reads_new_clip_hint_from_same_point(monkeypatch):
    messages = probe(monkeypatch, "2:03:11", "2:01:00 for 1:00:00")
    result = playlist.fl_probe_playlist_clip(1287, 878, 600, 206)
    assert result["start_display"] == "2:01:00"
    assert result["length_display"] == "1:00:00"
    assert messages == [
        ("playlist-ruler", 1287, 878, 600, 206),
        ("playlist-hover", 1287, 878, 600, 206),
    ]


def test_refuses_stale_clip_hint_at_ruler(monkeypatch):
    messages = probe(monkeypatch, "2:01:00 for 1:00:00", "")
    with pytest.raises(RuntimeError, match="ruler"):
        playlist.fl_probe_playlist_clip(200, 300, 140, 180)
    assert len(messages) == 1


def test_refuses_blank_grid(monkeypatch):
    probe(monkeypatch, "2:03:11", "2:03:11")
    with pytest.raises(RuntimeError, match="clip timing"):
        playlist.fl_probe_playlist_clip(200, 300, 140, 180)


@pytest.mark.parametrize("sources", [{}, {"pattern": 1, "channel": 0}])
def test_place_requires_one_source_before_saving(sources):
    from fl_live.playlist_edit import fl_playlist_edit_and_save

    with pytest.raises(ValueError, match="one of pattern or channel"):
        fl_playlist_edit_and_save(
            "/missing.flp", "token", "revision", 0, "place", track=1, tick=0, **sources
        )


def test_select_channel_by_type_and_unique_name():
    from fl_live.playlist_edit import _placement_source

    audio = SimpleNamespace(name="Bass", kind=4, is_automation=False)
    automation = SimpleNamespace(name="Bass", kind=5, is_automation=True)
    image = SimpleNamespace(channels={0: audio, 1: automation})
    assert _placement_source(image, None, 0) == ("audio", "Bass")
    assert _placement_source(image, None, 1) == ("automation", "Bass")
    image.channels[2] = audio
    with pytest.raises(ValueError, match="unique name"):
        _placement_source(image, None, 0)
    with pytest.raises(ValueError, match="existing audio or automation"):
        _placement_source(image, None, 3)


def test_grip_interval_uses_widest_exposed_region():
    from fl_live.playlist_edit import _grip_interval

    assert _grip_interval(30, 200, [(90, 130), (120, 150), (5, 35)]) == (35, 90)
    assert _grip_interval(30, 200, [(200, 300)]) == (30, 200)
    with pytest.raises(ValueError, match="visible portion"):
        _grip_interval(30, 200, [(10, 170), (170, 230)])


def test_audio_overlap_preserves_neighbour_fade():
    from types import SimpleNamespace
    from fl_live.files_flp import AUDIO_KIND
    from fl_live.playlist_edit import _check_audio_overlap

    image = SimpleNamespace(channels={0: SimpleNamespace(is_automation=False, kind=AUDIO_KIND)})
    target = dict(clip_id=8, track=1, tick=0, length=48, channel=0, pattern=None)
    other = dict(target, clip_id=5, tick=48)
    _check_audio_overlap(image, [target, other], target, [(1, 0), (2, 48)])
    with pytest.raises(ValueError, match="fade on clip 5"):
        _check_audio_overlap(image, [target, other], target, [(1, 1)])
