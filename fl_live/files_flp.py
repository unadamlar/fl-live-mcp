"""Event-preserving edits of saved FL Studio projects."""

from __future__ import annotations

import hashlib
import math
import os
import struct
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import Literal

import flpkit
from flpkit import codec
from flpkit.codec import FlpError, Target, frame_event
from flpkit.detect import PATTERN_INDEX_BASE, PLAYLIST_TRACK_SPACE, playlist_stride
from flpkit.formats.automation import AutomationFormat
from flpkit.formats.notes import (
    NOTE_FLAGS_DEFAULT,
    NOTE_SIZE,
    NOTE_STRUCT,
    Note,
    NotesFormat,
)
from flpkit.formats.playlist import RECORD_HEAD, PlaylistFormat
from flpkit.formats.tempo import TempoFormat

from .files_spec import ChannelClip, PlaylistEdit, SongSpec

PATTERN_NEW, PATTERN_NAME, PATTERN_NOTES = 65, 193, 224
CHANNEL_NEW, CHANNEL_SAMPLE = 64, 196
ARRANGEMENT_NEW, ARRANGEMENT_NAME, PLAYLIST = 99, 241, 233
TRACK_DATA, TRACK_NAME = 238, 239
INSERT_NAME, INSERT_FLAGS = 204, 236
SONG_MODE, PROJECT_TEMPO = 9, 156
INITIAL_CONTROL_VALUES = 216
TEMPO_CONTROL = 0x40000005
INITIAL_CONTROL = struct.Struct("<IIi")
AUDIO_KIND = 4
PLACEABLE_STRIDES = {60, 80, 88}
# Only for projects with no records to inspect. Even 24.2 builds differ.
EMPTY_PLAYLIST_STRIDES = {
    "24.2.2.4649": 60,
    "24.2.99.4720": 80,
    "25.2.5.5319": 80,
    "26.2.1.5875": 88,
}
COMMON_CLIP_BYTES = bytes.fromhex("78 00 40 00 40 64 80 80")
MAX_TICKS = 0xFFFFFFFF


@dataclass
class PatternEvents:
    start: int
    notes: int | None = None
    name: int | None = None


@dataclass
class ArrangementEvents:
    name: str = ""
    clips: int | None = None
    tracks: dict[int, int] = field(default_factory=dict)
    track_names: dict[int, int] = field(default_factory=dict)


class ProjectImage:
    """One consistent project snapshot and its event offsets."""

    def __init__(self, path: Path, data: bytes):
        self.path = path
        self.name = path.name
        self.data = data
        header, raw = codec.chunks(data)
        self.stream = codec.Stream(raw)
        self.events = list(self.stream)
        self.ppq = int.from_bytes(header[4:6], "little")
        self.header_size = 8 + len(header) + 8
        self.project = flpkit.read(self)
        self.encoding = (
            "utf-16-le"
            if self.project.fl_version
            and tuple(map(int, self.project.fl_version.split(".")[:2])) >= (11, 5)
            else "latin-1"
        )
        self.channels = {channel.index: channel for channel in self.project.channels}
        self.patterns: dict[int, PatternEvents] = {}
        self.arrangements: dict[int, ArrangementEvents] = {}
        self.sample_events: dict[int, int] = {}
        self.song_mode: int | None = None
        self.mixer: list[dict] = []
        self._index_events()

    def read_bytes(self) -> bytes:
        # flpkit's read-only parser reads a path-like object's bytes and name.
        return self.data

    def payload(self, index: int) -> bytes:
        _, off, size = self.events[index]
        return bytes(self.stream[off : off + size])

    def event_bytes(self, index: int) -> bytes:
        _, off, size = self.events[index]
        if index:
            _, prev_off, prev_size = self.events[index - 1]
            start = prev_off + prev_size
        else:
            start = 0
        return bytes(self.stream[start : off + size])

    def text(self, index: int) -> str:
        return self.payload(index).decode(self.encoding).rstrip("\0")

    def _index_events(self) -> None:
        pattern = arrangement = channel = track = None
        insert_name = ""
        for i, (scope, tag, _head, _off, _size) in enumerate(
            self.stream.channel_events()
        ):
            if tag == INSERT_NAME:
                insert_name = self.text(i)
            elif tag == INSERT_FLAGS:
                raw = self.payload(i)
                flags = int.from_bytes(raw[4:8], "little") if len(raw) >= 8 else None
                self.mixer.append(
                    {
                        "insert": len(self.mixer),
                        "name": insert_name,
                        "effects_enabled": bool(flags & 4)
                        if flags is not None
                        else None,
                        "channel_locked": bool(flags & 0x2000)
                        if flags is not None
                        else None,
                    }
                )
                insert_name = ""
            if self.mixer:
                continue
            if tag == SONG_MODE:
                self.song_mode = i
            elif tag == PATTERN_NEW and channel is None and arrangement is None:
                pattern = self.patterns.setdefault(
                    int.from_bytes(self.payload(i), "little"), PatternEvents(i)
                )
            elif tag == PATTERN_NOTES and pattern is not None:
                if pattern.notes is not None:
                    raise FlpError("Pattern has more than one notes event")
                pattern.notes = i
            elif tag == PATTERN_NAME and pattern is not None:
                pattern.name = i
            elif tag == CHANNEL_NEW or (scope is not None and tag in (21, 219)):
                channel, pattern = scope, None
            elif tag == CHANNEL_SAMPLE and channel is not None and arrangement is None:
                self.sample_events[channel] = i
            elif tag == ARRANGEMENT_NEW:
                index = int.from_bytes(self.payload(i), "little")
                if index in self.arrangements:
                    raise FlpError(f"Arrangement {index} occurs more than once")
                arrangement = self.arrangements.setdefault(index, ArrangementEvents())
                pattern = channel = track = None
            elif tag == ARRANGEMENT_NAME and arrangement is not None:
                arrangement.name = self.text(i)
            elif tag == PLAYLIST:
                if arrangement is None:
                    arrangement = self.arrangements.setdefault(0, ArrangementEvents())
                if arrangement.clips is not None:
                    raise FlpError("Arrangement has more than one playlist event")
                arrangement.clips = i
            elif tag == TRACK_DATA and arrangement is not None:
                track = int.from_bytes(self.payload(i)[:4], "little")
                arrangement.tracks[track] = i
            elif tag == TRACK_NAME and arrangement is not None and track is not None:
                arrangement.track_names[track] = i

    def playlist_blob(self, arrangement: ArrangementEvents) -> bytes:
        return self.payload(arrangement.clips) if arrangement.clips is not None else b""

    def playlist_layouts(self):
        blobs = {i: self.playlist_blob(a) for i, a in self.arrangements.items()}
        strides = {i: playlist_stride(b) for i, b in blobs.items() if b}
        writable = {
            i: size
            if size in PLACEABLE_STRIDES and blobs[i][16:24] == COMMON_CLIP_BYTES
            else None
            for i, size in strides.items()
        }
        if not strides:
            fallback = EMPTY_PLAYLIST_STRIDES.get(self.project.fl_version)
        elif len(set(writable.values())) == 1:
            fallback = next(iter(writable.values()))
        else:
            fallback = None
        for i, arrangement in self.arrangements.items():
            if i not in strides:
                writable[i] = fallback if arrangement.clips is not None else None
        return blobs, strides, writable

    def track_link(self, arrangement: ArrangementEvents, track: int) -> dict | None:
        raw = self.payload(arrangement.tracks[track])
        if len(raw) != 70 or not raw[49]:
            return None
        kind = {1: "mixer_insert", 3: "channel"}.get(raw[49], "unknown")
        offset = 53 if kind == "mixer_insert" else 57
        return {
            "kind": kind,
            "target": int.from_bytes(raw[offset : offset + 4], "little", signed=True),
        }

    def summary(self) -> dict:
        note_counts = Counter(note.pattern for note in self.project.notes)
        patterns = self.patterns.keys() | note_counts.keys()
        play_counts = Counter(item.arrangement for item in self.project.playlist)
        return {
            "path": str(self.path),
            "sha256": hashlib.sha256(self.data).hexdigest(),
            "fl_version": self.project.fl_version,
            "title": self.project.title,
            "trial_saved": self.project.trial_saved,
            "tempo_bpm": self.project.tempo,
            "ppq": self.ppq,
            "channels": [
                {
                    "index": channel.index,
                    "name": channel.name,
                    "kind": channel.kind,
                    "sample_path": channel.sample_path or None,
                    "automation_points": len(channel.automation),
                    "plugin": _plugin_name(channel.plugin),
                }
                for channel in self.channels.values()
            ],
            "patterns": [
                {
                    "pattern": pattern,
                    "name": self.text(meta.name)
                    if (meta := self.patterns.get(pattern)) and meta.name is not None
                    else "",
                    "notes": note_counts[pattern],
                }
                for pattern in sorted(patterns)
            ],
            "arrangements": [
                {
                    "index": index,
                    "name": arrangement.name,
                    "clips": play_counts[index],
                    "record_bytes": playlist_stride(blob)
                    if (blob := self.playlist_blob(arrangement))
                    else None,
                }
                for index, arrangement in self.arrangements.items()
            ],
        }


def _plugin_name(plugin) -> str | None:
    if plugin is None:
        return None
    if plugin.vst is not None and plugin.vst.name:
        return plugin.vst.name
    return plugin.name


def _source_path(path: str) -> Path:
    source = Path(path).expanduser().resolve(strict=True)
    if source.suffix.lower() != ".flp" or not source.is_file():
        raise ValueError(f"Expected a saved .flp project: {source}")
    return source


def read_image(path: str) -> ProjectImage:
    source = _source_path(path)
    return ProjectImage(source, source.read_bytes())


def inspect_file(
    path: str,
    detail: Literal["summary", "playlist", "notes", "automation", "mixer"] = "summary",
    arrangement: int = 0,
    pattern: int | None = None,
    channel: int | None = None,
) -> dict:
    """Inspect a saved .flp. Time positions are measured in quarter-note beats."""
    image = read_image(path)
    summary = image.summary()
    if detail == "summary":
        return summary
    if detail == "playlist":
        meta = image.arrangements.get(arrangement)
        if meta is None:
            raise ValueError(f"Arrangement {arrangement} does not exist")
        clips = PlaylistFormat().decode(image.playlist_blob(meta), image.ppq)
        tracks = set(meta.track_names) | {clip.track for clip in clips}
        tracks.update(track for track in meta.tracks if image.track_link(meta, track))
        return {
            "path": summary["path"],
            "sha256": summary["sha256"],
            "arrangement": arrangement,
            "tracks": [
                {
                    "track": track,
                    "name": image.text(meta.track_names[track])
                    if track in meta.track_names
                    else "",
                    "link": image.track_link(meta, track)
                    if track in meta.tracks
                    else None,
                }
                for track in sorted(tracks)
            ],
            "clips": [
                {
                    "index": index,
                    "track": clip.track,
                    "start_beats": clip.start,
                    "length_beats": clip.length,
                    "pattern": clip.pattern,
                    "channel": clip.channel,
                    "group": clip.group,
                    "kind": _clip_kind(image, clip.pattern, clip.channel),
                }
                for index, clip in enumerate(clips)
            ],
        }
    if detail == "notes":
        if pattern is None:
            raise ValueError("Choose a pattern to inspect")
        if pattern not in image.patterns and not any(
            n.pattern == pattern for n in image.project.notes
        ):
            raise ValueError(f"Pattern {pattern} does not exist")
        return {
            "path": summary["path"],
            "pattern": pattern,
            "notes": [
                {
                    "channel": note.channel,
                    "key": note.key,
                    "start_beats": note.position / image.ppq,
                    "length_beats": note.length / image.ppq,
                    "velocity": note.velocity / 127,
                    "pan": note.pan / 128,
                }
                for note in image.project.notes_in(pattern, channel)
            ],
        }
    if detail == "automation":
        if channel is not None and (
            channel not in image.channels or not image.channels[channel].is_automation
        ):
            raise ValueError(f"Channel {channel} is not an automation clip")
        return {
            "path": summary["path"],
            "automation": [
                {
                    "channel": ch.index,
                    "name": ch.name,
                    "points": [
                        {
                            "position_beats": p.position,
                            "value": p.value,
                            "tension": p.tension,
                        }
                        for p in ch.automation
                    ],
                }
                for ch in image.channels.values()
                if ch.is_automation and (channel is None or channel == ch.index)
            ],
        }
    if detail == "mixer":
        effects = defaultdict(list)
        for effect in image.project.mixer:
            effects[effect.insert].append(
                {"slot": effect.slot, "plugin": _plugin_name(effect.plugin)}
            )
        return {
            "path": summary["path"],
            "inserts": [
                {**row, "plugins": effects[row["insert"]]} for row in image.mixer
            ],
        }
    raise ValueError(f"Unknown FLP detail view: {detail}")


def _clip_kind(image: ProjectImage, pattern: int | None, channel: int | None) -> str:
    if pattern is not None:
        return "pattern"
    source = image.channels.get(channel)
    if source is not None:
        if source.is_automation:
            return "automation"
        if source.kind == AUDIO_KIND:
            return "audio"
    return "unknown"


def _sample_path_type(sample: str) -> str:
    if sample.startswith("%"):
        return "fl_variable"
    if PureWindowsPath(sample).drive:
        return "windows_absolute"
    if Path(sample).is_absolute():
        return "absolute"
    return "relative"


def _sample_path_info(channel, directory: Path) -> dict:
    sample = channel.sample_path
    kind = _sample_path_type(sample)
    if kind == "absolute":
        exists = Path(sample).is_file()
    elif kind == "relative":
        exists = (directory / sample.replace("\\", "/")).is_file()
    else:
        exists = None
    return {"channel": channel.index, "path": sample, "kind": kind, "exists": exists}


def check_template(path: str) -> dict:
    """Report known template constraints and the sample paths referenced by the project."""
    image = read_image(path)
    linked = [
        {"arrangement": index, "track": track, **link}
        for index, arrangement in image.arrangements.items()
        for track in arrangement.tracks
        if (link := image.track_link(arrangement, track))
    ]
    loaded = {effect.insert for effect in image.project.mixer}
    bypassed = [
        row
        for row in image.mixer
        if row["effects_enabled"] is False and (row["name"] or row["insert"] in loaded)
    ]
    blobs, _, writable = image.playlist_layouts()
    return {
        "path": str(image.path),
        "fl_version": image.project.fl_version,
        "linked_playlist_tracks": linked,
        "insert_effect_chains_bypassed": bypassed,
        "channel_locked_inserts": [row for row in image.mixer if row["channel_locked"]],
        "sample_paths": [
            _sample_path_info(ch, image.path.parent)
            for ch in image.channels.values()
            if ch.sample_path
        ],
        "unsupported_new_clip_arrangements": [
            i for i, size in writable.items() if size is None
        ],
        "has_clip_record_example": any(blobs.values()),
        "automation_channels": [
            ch.index for ch in image.channels.values() if ch.is_automation
        ],
        "trial_saved": image.project.trial_saved,
    }


def _uint_ticks(beats: float, ppq: int, label: str, *, length: bool = False) -> int:
    ticks = beats * ppq
    if not math.isfinite(ticks) or ticks > MAX_TICKS:
        raise ValueError(f"{label} is outside the FLP tick range")
    value = round(ticks)
    if length and value == 0:
        raise ValueError(f"{label} is shorter than one quantized tick at PPQ {ppq}")
    return value


def _unique(values, label: str) -> None:
    seen = set()
    for value in values:
        if value in seen:
            raise ValueError(f"Duplicate {label}: {value}")
        seen.add(value)


class SongEdit:
    """Plan every splice against the same source, then verify the staged FLP."""

    def __init__(self, image: ProjectImage, spec: SongSpec):
        self.image = image
        self.spec = spec
        self.ppq = image.ppq
        self.replace: dict[int, bytes] = {}
        self.insert: dict[int, list[bytes]] = defaultdict(list)
        self.playlist_payloads: dict[int, bytes] = {}
        self.patterns = set(image.patterns) | {
            edit.pattern for edit in spec.notes if edit.notes
        }
        self.patterns.update(edit.pattern for edit in spec.pattern_names)
        self.rebound_samples = {edit.channel for edit in spec.sample_paths}
        self.rebound_curves = {edit.channel for edit in spec.automation}
        self._next_clip_id = 1
        self.initialized_tempo_values = 0

    def _put(self, index: int, tag: int, payload: bytes) -> None:
        if self.image.events[index][0] != tag:
            raise FlpError(f"Event {tag} expected at index {index}")
        if payload != self.image.payload(index):
            self.replace[index] = frame_event(tag, payload)

    def _add(self, before: int, tag: int, payload: bytes) -> None:
        self.insert[before].append(frame_event(tag, payload))

    def _text(self, value: str) -> bytes:
        try:
            return (value + "\0").encode(self.image.encoding)
        except UnicodeError as exc:
            raise ValueError(
                f"{value!r} cannot be encoded for this FL Studio version"
            ) from exc

    def plan(self) -> tuple[bytes, dict]:
        if self.image.project.trial_saved:
            raise FlpError("The source FLP is a scrambled trial save")
        if self.spec.tempo_bpm is not None:
            encoded = TempoFormat().encode([self.spec.tempo_bpm], self.ppq)
            tempo_events = [
                i
                for i, (tag, _, _) in enumerate(self.image.events)
                if tag == PROJECT_TEMPO
            ]
            if len(tempo_events) != 1:
                raise FlpError(
                    "The source FLP must contain exactly one modern tempo event to set tempo"
                )
            self._put(tempo_events[0], PROJECT_TEMPO, encoded)
            self.initialized_tempo_values = self._tempo_initializers(encoded)
        self._notes()
        self._samples()
        self._automation()
        self._playlists()
        if not any((self.replace, self.insert)):
            raise ValueError("The song spec did not change any on-disk project data")
        return self._render(), {
            "note_scopes": len(self.spec.notes),
            "pattern_names": len(self.spec.pattern_names),
            "sample_paths": len(self.spec.sample_paths),
            "automation_curves": len(self.spec.automation),
            "arrangements": len(self.spec.playlists),
            "initialized_tempo_values": self.initialized_tempo_values,
        }

    def _tempo_initializers(self, tempo: bytes) -> int:
        # FL applies song-start controller values when Song mode starts.
        # Each event 216 record has a prefix, a REC_* target, and its value.
        changes = 0
        for index, (tag, _, size) in enumerate(self.image.events):
            if tag != INITIAL_CONTROL_VALUES or size % INITIAL_CONTROL.size:
                continue
            data = bytearray(self.image.payload(index))
            for record, (prefix, target, _) in enumerate(
                INITIAL_CONTROL.iter_unpack(data)
            ):
                if prefix == 0 and target == TEMPO_CONTROL:
                    value_offset = record * INITIAL_CONTROL.size + 8
                    if data[value_offset : value_offset + 4] != tempo:
                        data[value_offset : value_offset + 4] = tempo
                        changes += 1
            self._put(index, INITIAL_CONTROL_VALUES, data)
        return changes

    def _notes(self) -> None:
        _unique(
            ((edit.pattern, edit.channel) for edit in self.spec.notes),
            "pattern/channel edit",
        )
        _unique((edit.pattern for edit in self.spec.pattern_names), "pattern name edit")
        groups = defaultdict(list)
        for edit in self.spec.notes:
            if edit.channel not in self.image.channels:
                raise ValueError(f"Channel {edit.channel} does not exist")
            if self.image.channels[edit.channel].is_automation:
                raise ValueError(
                    f"Automation channel {edit.channel} cannot take piano-roll notes"
                )
            groups[edit.pattern].append(edit)
        names = {edit.pattern: edit.name for edit in self.spec.pattern_names}
        anchor = next(
            (i + 1 for i, (tag, _, _) in enumerate(self.image.events) if tag == 146),
            None,
        )
        for pattern in sorted(groups.keys() | names.keys()):
            meta = self.image.patterns.get(pattern)
            blob = (
                self.image.payload(meta.notes)
                if meta and meta.notes is not None
                else b""
            )
            if len(blob) % NOTE_SIZE:
                raise FlpError(f"Pattern {pattern} has a truncated notes event")
            records = [blob[i : i + NOTE_SIZE] for i in range(0, len(blob), NOTE_SIZE)]
            records = self._patch_notes(records, groups[pattern])
            if meta is None:
                if anchor is None:
                    raise FlpError("This FLP has no pattern section anchor")
                if not records and pattern not in names:
                    raise ValueError(
                        f"Cannot clear notes from nonexistent pattern {pattern}"
                    )
                self._add(anchor, PATTERN_NEW, pattern.to_bytes(2, "little"))
                if records:
                    self._add(anchor, PATTERN_NOTES, b"".join(records))
                if pattern in names:
                    self._add(anchor, PATTERN_NAME, self._text(names[pattern]))
                continue
            if groups[pattern]:
                if meta.notes is not None:
                    self._put(meta.notes, PATTERN_NOTES, b"".join(records))
                elif records:
                    self._add(meta.start + 1, PATTERN_NOTES, b"".join(records))
            if pattern in names:
                name = self._text(names[pattern])
                if meta.name is None:
                    self._add(meta.start + 1, PATTERN_NAME, name)
                else:
                    self._put(meta.name, PATTERN_NAME, name)

    def _patch_notes(self, records: list[bytes], edits) -> list[bytes]:
        if not edits:
            return records
        replaced = {edit.channel for edit in edits if edit.mode == "replace"}
        kept = [
            raw for raw in records if int.from_bytes(raw[6:8], "little") not in replaced
        ]
        for edit in edits:
            notes = []
            for note in edit.notes:
                start = _uint_ticks(note.start_beats, self.ppq, "Note start")
                length = _uint_ticks(
                    note.length_beats, self.ppq, "Note length", length=True
                )
                if start + length > MAX_TICKS:
                    raise ValueError("Note end is outside the FLP tick range")
                notes.append(
                    Note(
                        key=note.key,
                        start=start / self.ppq,
                        length=length / self.ppq,
                        velocity=note.velocity,
                        pan=note.pan,
                        channel=edit.channel,
                        flags=NOTE_FLAGS_DEFAULT,
                    )
                )
            blob = NotesFormat().encode(notes, self.ppq)
            kept.extend(blob[i : i + NOTE_SIZE] for i in range(0, len(blob), NOTE_SIZE))
        return sorted(kept, key=lambda raw: NOTE_STRUCT.unpack_from(raw)[0])

    def _samples(self) -> None:
        _unique((edit.channel for edit in self.spec.sample_paths), "sample path edit")
        for edit in self.spec.sample_paths:
            channel = self.image.channels.get(edit.channel)
            event = self.image.sample_events.get(edit.channel)
            if channel is None or channel.kind != AUDIO_KIND or event is None:
                raise ValueError(
                    f"Channel {edit.channel} needs an existing audio clip sample slot"
                )
            self._put(event, CHANNEL_SAMPLE, self._text(edit.fl_path))

    def _automation(self) -> None:
        _unique(
            (edit.channel for edit in self.spec.automation), "automation curve edit"
        )
        events_by_head = {}
        head = 0
        for index, (_, offset, size) in enumerate(self.image.events):
            events_by_head[head] = index
            head = offset + size
        for edit in self.spec.automation:
            points = sorted(edit.points, key=lambda point: point.position_beats)
            if points[0].position_beats != 0:
                raise ValueError(
                    f"Automation channel {edit.channel} must start at beat zero"
                )
            if points[-1].position_beats <= 0:
                raise ValueError(
                    f"Automation channel {edit.channel} needs positive duration"
                )
            _uint_ticks(points[-1].position_beats, self.ppq, "Automation end")
            fmt = AutomationFormat()
            site = fmt.locate(self.image.stream, Target(channel=edit.channel))
            encoded = fmt.encode(
                [
                    flpkit.AutomationPointSpec(p.position_beats, p.value, p.tension)
                    for p in points
                ],
                self.ppq,
            )
            self._put(events_by_head[site.head], fmt.event_id, encoded)

    def _playlists(self) -> None:
        _unique((edit.arrangement for edit in self.spec.playlists), "playlist edit")
        if not self.spec.playlists:
            return
        blobs, strides, writable = self.image.playlist_layouts()
        # Stock templates in Pattern mode ignore the Playlist during export.
        mode = self.image.song_mode
        if (
            mode is not None
            and not strides
            and any(edit.clips for edit in self.spec.playlists)
        ):
            self._put(mode, SONG_MODE, b"\x01")
        all_clip_ids = [
            struct.unpack_from("<I", blob, start + 32)[0]
            for arrangement, blob in blobs.items()
            if (stride := strides.get(arrangement)) in PLACEABLE_STRIDES
            for start in range(0, len(blob), stride)
        ]
        self._next_clip_id = max(all_clip_ids, default=0) + 1
        for edit in self.spec.playlists:
            meta = self.image.arrangements.get(edit.arrangement)
            if meta is None:
                raise ValueError(f"Arrangement {edit.arrangement} does not exist")
            self._tracks(edit, meta)
            if edit.mode == "merge" and not any((edit.clips, edit.moves, edit.remove)):
                continue
            if meta.clips is None:
                raise FlpError(
                    f"Arrangement {edit.arrangement} needs an existing playlist event"
                )
            blob = blobs[edit.arrangement]
            stride = strides.get(edit.arrangement)
            if blob and stride is None:
                raise FlpError(
                    f"Cannot decode playlist in arrangement {edit.arrangement}"
                )
            records = (
                [blob[i : i + stride] for i in range(0, len(blob), stride)]
                if stride
                else []
            )
            kept = self._move_and_remove(edit, records)
            if edit.clips:
                source_stride = writable[edit.arrangement]
                if source_stride is None:
                    raise FlpError(
                        "No supported playlist record for this arrangement. "
                        "Place a clip in FL Studio and save the template first."
                    )
                kept.extend(
                    self._new_record(clip, source_stride) for clip in edit.clips
                )
            encoded = b"".join(
                sorted(kept, key=lambda raw: struct.unpack_from("<I", raw)[0])
            )
            self._put(meta.clips, PLAYLIST, encoded)
            self.playlist_payloads[edit.arrangement] = encoded

    def _move_and_remove(self, edit: PlaylistEdit, records: list[bytes]) -> list[bytes]:
        if edit.mode == "replace":
            if edit.moves or edit.remove:
                raise ValueError("Clip indexes apply only to merge edits")
            return []
        _unique(
            [*edit.remove, *(move.index for move in edit.moves)], "playlist clip index"
        )
        removed = set(edit.remove)
        moves = {move.index: move for move in edit.moves}
        if (removed | moves.keys()) - set(range(len(records))):
            raise ValueError(f"A clip index is outside arrangement {edit.arrangement}")
        result = []
        for index, original in enumerate(records):
            if index in removed:
                continue
            if (move := moves.get(index)) is None:
                result.append(original)
                continue
            raw = bytearray(original)
            start = _uint_ticks(move.start_beats, self.ppq, "Clip start")
            if start + struct.unpack_from("<I", raw, 8)[0] > MAX_TICKS:
                raise ValueError("Clip end is outside the FLP tick range")
            struct.pack_into("<I", raw, 0, start)
            struct.pack_into("<H", raw, 12, PLAYLIST_TRACK_SPACE - move.track)
            result.append(bytes(raw))
        return result

    def _new_record(self, clip, stride: int) -> bytes:
        start = _uint_ticks(clip.start_beats, self.ppq, "Clip start")
        length = _uint_ticks(clip.length_beats, self.ppq, "Clip length", length=True)
        if start + length > MAX_TICKS:
            raise ValueError("Clip end is outside the FLP tick range")
        if isinstance(clip, ChannelClip):
            if _clip_kind(self.image, None, clip.channel) != clip.kind:
                raise ValueError(
                    f"Channel {clip.channel} is not a {clip.kind} clip channel"
                )
            channel = self.image.channels[clip.channel]
            if clip.kind == "audio" and not (
                channel.sample_path or clip.channel in self.rebound_samples
            ):
                raise ValueError(f"Audio channel {clip.channel} has no sample path")
            if clip.kind == "automation" and not (
                channel.automation or clip.channel in self.rebound_curves
            ):
                raise ValueError(f"Automation channel {clip.channel} has no curve")
            item = clip.channel
        else:
            if clip.pattern not in self.patterns:
                raise ValueError(f"Pattern {clip.pattern} does not exist")
            item = PATTERN_INDEX_BASE + clip.pattern
        raw = bytearray(stride)
        RECORD_HEAD.pack_into(
            raw,
            0,
            start,
            PATTERN_INDEX_BASE,
            item,
            length,
            PLAYLIST_TRACK_SPACE - clip.track,
            0,
        )
        raw[16:24] = COMMON_CLIP_BYTES
        # Channel cut windows use floats; pattern windows use ticks. An
        # uncut channel clip also needs unity gain to play its sample.
        if isinstance(clip, ChannelClip):
            struct.pack_into("<ff", raw, 24, -1.0, -1.0)
        else:
            struct.pack_into("<II", raw, 24, 0, length)
        if self._next_clip_id > MAX_TICKS:
            raise ValueError("The FLP has no available playlist clip identifiers")
        struct.pack_into("<I", raw, 32, self._next_clip_id)
        self._next_clip_id += 1
        struct.pack_into("<f", raw, 52, 1.0)
        if stride in (80, 88):
            struct.pack_into("<d", raw, 64, 1.0)
        if stride == 80 and clip.kind == "audio":
            raw[56:58] = bytes.fromhex("08 80")
        if stride == 88:
            # FL 26's saved default at this offset is -1. The eight
            # trailing bytes and the default audio fade flags are zero.
            struct.pack_into("<i", raw, 76, -1)
        return bytes(raw)

    def _tracks(self, edit: PlaylistEdit, arrangement: ArrangementEvents) -> None:
        _unique((track.track for track in edit.tracks), "playlist track edit")
        for track in edit.tracks:
            event = arrangement.tracks.get(track.track)
            if event is None:
                raise ValueError(
                    f"Playlist track {track.track} does not exist in arrangement {edit.arrangement}"
                )
            payload = bytearray(self.image.payload(event))
            if len(payload) != 70:
                raise FlpError(f"Unsupported layout for playlist track {track.track}")
            if track.name is not None and payload[49] and not track.unlink:
                raise ValueError(
                    f"Playlist track {track.track} is linked. Set unlink=true to rename it"
                )
            if track.unlink:
                payload[49] = 0
                payload[53:61] = b"\xff" * 8
                self._put(event, TRACK_DATA, bytes(payload))
            if track.name is not None:
                encoded = self._text(track.name)
                current_name = arrangement.track_names.get(track.track)
                if current_name is None:
                    self._add(event + 1, TRACK_NAME, encoded)
                else:
                    self._put(current_name, TRACK_NAME, encoded)

    def _render(self) -> bytes:
        image = self.image
        body = bytearray()
        for index in range(len(image.events)):
            body.extend(b"".join(self.insert.get(index, ())))
            event = self.replace.get(index)
            body.extend(event if event is not None else image.event_bytes(index))
        body.extend(b"".join(self.insert.get(len(image.events), ())))
        return (
            image.data[: image.header_size - 4]
            + len(body).to_bytes(4, "little")
            + body
            + image.data[image.header_size + len(image.stream) :]
        )

    def verify(self, output: ProjectImage) -> None:
        if (
            self.image.project.mixer != output.project.mixer
            or self.image.mixer != output.mixer
        ):
            raise FlpError("Mixer readback changed during arrangement edit")
        if (
            self.image.channels.keys() != output.channels.keys()
            or self.ppq != output.ppq
        ):
            raise FlpError("Rack or tick resolution changed during arrangement edit")
        if (
            self.spec.tempo_bpm is not None
            and output.project.tempo != round(self.spec.tempo_bpm * 1000) / 1000
        ):
            raise FlpError("Tempo readback differs")
        for edit in self.spec.pattern_names:
            index = output.patterns[edit.pattern].name
            if index is None or output.text(index) != edit.name:
                raise FlpError(f"Name readback differs for pattern {edit.pattern}")
        for edit in self.spec.sample_paths:
            if output.channels[edit.channel].sample_path != edit.fl_path:
                raise FlpError(
                    f"Sample path readback differs for channel {edit.channel}"
                )
        for edit in self.spec.automation:
            points = output.channels[edit.channel].automation
            expected = sorted(edit.points, key=lambda point: point.position_beats)
            if len(points) != len(expected) or any(
                not math.isclose(
                    actual.position, sent.position_beats, rel_tol=1e-12, abs_tol=1e-12
                )
                or actual.value != sent.value
                or actual.tension
                != struct.unpack("<f", struct.pack("<f", sent.tension))[0]
                for actual, sent in zip(points, expected)
            ):
                raise FlpError(
                    f"Automation readback differs for channel {edit.channel}"
                )
        if self.image.song_mode in self.replace and (
            output.song_mode is None or output.payload(output.song_mode) != b"\x01"
        ):
            raise FlpError("Song mode readback differs")
        for index, blob in self.playlist_payloads.items():
            actual_blob = output.playlist_blob(output.arrangements[index])
            rows = sum(clip.arrangement == index for clip in output.project.playlist)
            if actual_blob != blob or rows != len(
                PlaylistFormat().decode(blob, self.ppq)
            ):
                raise FlpError(f"Playlist readback differs for arrangement {index}")
        for edit in self.spec.playlists:
            arrangement = output.arrangements[edit.arrangement]
            for track in edit.tracks:
                if track.unlink and output.track_link(arrangement, track.track):
                    raise FlpError(f"Playlist track {track.track} is still linked")
                if track.name is not None:
                    name = arrangement.track_names.get(track.track)
                    if name is None or output.text(name) != track.name:
                        raise FlpError(
                            f"Name readback differs for playlist track {track.track}"
                        )
        for selection in self.spec.notes:
            if selection.pattern not in output.patterns:
                raise FlpError(
                    f"Pattern {selection.pattern} is missing from the readback"
                )
            found = Counter(
                (n.position, n.length, n.key, n.velocity, n.pan)
                for n in output.project.notes_in(selection.pattern, selection.channel)
            )
            sent = Counter(
                (
                    round(n.start_beats * self.ppq),
                    round(n.length_beats * self.ppq),
                    n.key,
                    round(n.velocity * 127),
                    round(n.pan * 128),
                )
                for n in selection.notes
            )
            if (selection.mode == "replace" and found != sent) or sent - found:
                raise FlpError(
                    f"Notes readback differs for pattern {selection.pattern}, channel {selection.channel}"
                )


def build_song_file(source_flp: str, output_flp: str, spec: SongSpec | str) -> dict:
    """Build and verify a new on-disk FLP from a saved template and a song spec."""
    output = Path(output_flp).expanduser()
    if output.suffix.lower() != ".flp":
        raise ValueError("The new output path must use the .flp extension")
    output = output.parent.resolve(strict=True) / output.name
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"Output already exists: {output}")
    if isinstance(spec, str):
        spec = SongSpec.model_validate_json(Path(spec).expanduser().read_bytes())
    image = read_image(source_flp)
    source_hash = hashlib.sha256(image.data).hexdigest()
    if (
        spec.expected_source_sha256
        and source_hash != spec.expected_source_sha256.lower()
    ):
        raise ValueError(f"Source SHA-256 differs for {image.path}")
    edit = SongEdit(image, spec)
    built, changes = edit.plan()
    with tempfile.NamedTemporaryFile(
        prefix=".flp-stage-", suffix=".flp", dir=output.parent
    ) as stage:
        stage.write(built)
        stage.flush()
        os.fsync(stage.fileno())
        staged_bytes = Path(stage.name).read_bytes()
        if staged_bytes != built:
            raise FlpError("Staged FLP differs from the prepared data")
        staged = ProjectImage(output, staged_bytes)
        edit.verify(staged)
        os.link(stage.name, output)
    warnings = []
    if output.parent != image.path.parent and any(
        _sample_path_type(ch.sample_path) == "relative"
        for ch in staged.channels.values()
        if ch.sample_path
    ):
        warnings.append(
            "Relative sample paths are now interpreted from the output directory."
        )
    return {
        "source": str(image.path),
        "source_sha256": source_hash,
        "output": str(output),
        "output_sha256": hashlib.sha256(staged.data).hexdigest(),
        "tempo_bpm": staged.project.tempo,
        "ppq": staged.ppq,
        "changes": changes,
        "verified": "disk readback",
        "warnings": warnings,
    }
