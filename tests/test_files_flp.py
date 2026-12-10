import hashlib
import struct
from pathlib import Path

import pytest
from flpkit.codec import frame_event

from fl_live.files import build_song_file, check_template, inspect_file
from fl_live.files_flp import COMMON_CLIP_BYTES, ProjectImage, read_image
from fl_live.files_spec import SongSpec


def _text(value: str) -> bytes:
    return (value + "\0").encode("utf-16-le")


def _starter_clip(stride: int, item_index: int, track: int, group: int) -> bytes:
    clip = bytearray(stride)
    struct.pack_into("<IHHIHH", clip, 0, 0, 20480, item_index, 384, 500 - track, group)
    clip[16:24] = COMMON_CLIP_BYTES
    struct.pack_into("<I", clip, 32, track)
    struct.pack_into("<f", clip, 52, 0.9)
    struct.pack_into("<ff", clip, 24, -1.0, -1.0)
    if stride == 88:
        struct.pack_into("<dI", clip, 64, 1.0, 0)
        struct.pack_into("<i", clip, 76, -1)
    return bytes(clip)


@pytest.fixture(params=[60, 80, 88])
def template(tmp_path: Path, request):
    stride = request.param
    version = b"26.2.1.5875\0" if stride == 88 else b"25.2.5.5319\0"
    note = struct.Struct("<IHHIHHBBBBBBBB")
    points = struct.pack("<I", 2) + struct.pack("<ddf4s", 0, 0.2, 0, b"\0" * 4)
    points += struct.pack("<ddf4s", 4, 0.8, 0, b"\0" * 4)
    auto = b"A" * 17 + points + b"Z" * 112
    linked_track = bytearray(70)
    struct.pack_into("<I", linked_track, 0, 1)
    linked_track[49] = 3
    struct.pack_into("<ii", linked_track, 53, -1, 0)
    other_track = bytearray(70)
    struct.pack_into("<I", other_track, 0, 2)
    playlist = _starter_clip(stride, 2, 1, 7) + _starter_clip(stride, 3, 2, 0)
    stream = b"".join(
        frame_event(tag, payload)
        for tag, payload in [
            (199, version),
            *(((172, b"\x00"),) if stride == 88 else ()),
            (28, b"\x01"),
            (156, struct.pack("<I", 120018)),
            (146, b"\0" * 4),
            (216, struct.pack("<IIiIIi", 0, 0x40000005, 120018, 0, 0x40000006, 405)),
            (65, b"\x01\0"),
            (
                224,
                note.pack(0, 0x4000, 0, 48, 62, 0, 120, 0, 64, 0, 64, 100, 128, 128)
                + note.pack(
                    96, 0x4008, 1, 48, 64, 12, 118, 0, 64, 0, 64, 101, 128, 128
                ),
            ),
            (65, b"\x01\0"),
            (193, _text("Starter")),
            (64, b"\x00\0"),
            (21, b"\x02"),
            (203, _text("Instrument 1")),
            (64, b"\x01\0"),
            (21, b"\x02"),
            (203, _text("Instrument 2")),
            (64, b"\x02\0"),
            (21, b"\x04"),
            (196, _text("old.wav")),
            (64, b"\x03\0"),
            (21, b"\x05"),
            (234, auto),
            (99, b"\0" * 2),
            (241, _text("Arrangement")),
            (233, playlist),
            (238, linked_track),
            (239, _text("Linked")),
            (238, other_track),
            (204, _text("Dummy Master")),
            (236, struct.pack("<III", 0, 0x2048, 0)),
            (201, _text("A retained effect")),
            (212, b"\0" * 8),
            (213, b"opaque plugin state"),
            (98, b"\0" * 2),
        ]
    )
    path = tmp_path / "source.flp"
    path.write_bytes(
        b"FLhd"
        + struct.pack("<IHHH", 6, 0, 4, 96)
        + b"FLdt"
        + struct.pack("<I", len(stream))
        + stream
    )
    return path


def test_build_song_preserves_unedited_notes_plugins_and_clips(template):
    source = template.read_bytes()
    output = template.with_name("new.flp")
    spec = SongSpec.model_validate(
        {
            "tempo_bpm": 132.543,
            "expected_source_sha256": hashlib.sha256(source).hexdigest(),
            "notes": [
                {
                    "pattern": 1,
                    "channel": 0,
                    "notes": [{"key": 66, "start_beats": 0.5, "length_beats": 1}],
                },
                {
                    "pattern": 2,
                    "channel": 1,
                    "notes": [{"key": 72, "start_beats": 0, "length_beats": 2}],
                },
            ],
            "pattern_names": [{"pattern": 2, "name": "Chœur"}],
            "automation": [
                {
                    "channel": 3,
                    "points": [
                        {"position_beats": 0, "value": 0.6},
                        {"position_beats": 2, "value": 0.6},
                        {"position_beats": 2, "value": 0.1},
                        {"position_beats": 8, "value": 0.2, "tension": 0.3},
                    ],
                },
            ],
            "sample_paths": [{"channel": 2, "fl_path": "M:\\Fresh.wav"}],
            "playlists": [
                {
                    "tracks": [{"track": 1, "name": "Audio", "unlink": True}],
                    "moves": [{"index": 0, "track": 2, "start_beats": 1.5}],
                    "clips": [
                        {
                            "kind": "pattern",
                            "pattern": 2,
                            "track": 1,
                            "start_beats": 8,
                            "length_beats": 4,
                        },
                        {
                            "kind": "audio",
                            "channel": 2,
                            "track": 1,
                            "start_beats": 12,
                            "length_beats": 4,
                        },
                        {
                            "kind": "automation",
                            "channel": 3,
                            "track": 2,
                            "start_beats": 16,
                            "length_beats": 8,
                        },
                    ],
                },
            ],
        }
    )
    result = build_song_file(str(template), str(output), spec)
    assert template.read_bytes() == source
    assert result["tempo_bpm"] == 132.543 and result["verified"] == "disk readback"
    assert result["changes"]["initialized_tempo_values"] == 1
    previous = ProjectImage(template, source)
    built = read_image(str(output))
    control_event = next(i for i, (tag, _, _) in enumerate(built.events) if tag == 216)
    assert struct.unpack("<IIiIIi", built.payload(control_event)) == (
        0,
        0x40000005,
        132543,
        0,
        0x40000006,
        405,
    )
    assert built.project.mixer == previous.project.mixer
    assert b"opaque plugin state" in output.read_bytes()
    assert (
        previous.payload(previous.patterns[1].notes)[24:48]
        == built.payload(built.patterns[1].notes)[24:48]
    )
    assert built.summary()["patterns"][1]["name"] == "Chœur"
    assert built.channels[2].sample_path == "M:\\Fresh.wav"
    points = built.channels[3].automation
    assert [(p.position, p.value) for p in points] == [
        (0, 0.6),
        (2, 0.6),
        (2, 0.1),
        (8, 0.2),
    ]
    old_meta, new_meta = previous.arrangements[0], built.arrangements[0]
    old_playlist, new_playlist = (
        previous.playlist_blob(old_meta),
        built.playlist_blob(new_meta),
    )
    stride = len(old_playlist) // 2
    assert new_playlist[:stride] == old_playlist[stride:]
    assert new_playlist[stride + 14 : 2 * stride] == old_playlist[14:stride]
    assert [
        (c["kind"], c["start_beats"], c["track"])
        for c in inspect_file(str(output), "playlist")["clips"]
    ] == [
        ("automation", 0, 2),
        ("audio", 1.5, 2),
        ("pattern", 8, 1),
        ("audio", 12, 1),
        ("automation", 16, 2),
    ]
    assert struct.unpack_from("<ff", new_playlist, 3 * stride + 24) == (-1.0, -1.0)
    assert struct.unpack_from("<f", new_playlist, 3 * stride + 52) == (1.0,)
    if stride == 88:
        for offset in range(2 * stride, len(new_playlist), stride):
            assert new_playlist[offset + 64 : offset + 88] == struct.pack(
                "<dIiQ", 1.0, 0, -1, 0
            )
        assert new_playlist[3 * stride + 56 : 3 * stride + 58] == b"\x00\x00"
    assert built.track_link(new_meta, 1) is None
    assert (
        check_template(str(template))["insert_effect_chains_bypassed"][0]["name"]
        == "Dummy Master"
    )
    assert check_template(str(template))["linked_playlist_tracks"][0]["target"] == 0


def test_invalid_edit_leaves_no_output(template):
    output = template.with_name("should-not-exist.flp")
    with pytest.raises(ValueError, match="linked"):
        build_song_file(
            str(template),
            str(output),
            SongSpec.model_validate(
                {"playlists": [{"tracks": [{"track": 1, "name": "X"}]}]}
            ),
        )
    assert not output.exists()
    with pytest.raises(FileExistsError):
        build_song_file(str(template), str(template), SongSpec(tempo_bpm=145))
    assert not list(template.parent.glob(".flp-stage-*"))


def test_external_json_spec_and_exclusive_publication(template):
    target = template.with_name("song.flp")
    spec = template.with_name("song.json")
    spec.write_text('{"tempo_bpm": 142}')
    assert build_song_file(str(template), str(target), str(spec))["tempo_bpm"] == 142
    saved = target.read_bytes()
    spec.write_text('{"tempo_bpm": 143}')
    with pytest.raises(FileExistsError):
        build_song_file(str(template), str(target), str(spec))
    assert target.read_bytes() == saved
