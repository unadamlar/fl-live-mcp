"""Schema for a song built from an existing, saved FL Studio rack."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

Channel = Annotated[int, Field(ge=0, lt=20480)]
Pattern = Annotated[int, Field(ge=1, le=45055)]
Track = Annotated[int, Field(ge=1, le=500)]
Index = Annotated[int, Field(ge=0)]
Beat = Annotated[float, Field(ge=0)]
Length = Annotated[float, Field(gt=0)]
Normal = Annotated[float, Field(ge=0, le=1)]
Name = Annotated[str, Field(min_length=1, max_length=255, pattern=r"^[^\x00]+$")]


class FileSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class NoteSpec(FileSpec):
    key: Annotated[int, Field(ge=0, le=127)]
    start_beats: Beat
    length_beats: Length
    velocity: Normal = 0.8
    pan: Normal = 0.5


class NotesEdit(FileSpec):
    pattern: Pattern
    channel: Channel
    notes: list[NoteSpec]
    mode: Literal["merge", "replace"] = "replace"


class PatternName(FileSpec):
    pattern: Pattern
    name: Name


class AudioSample(FileSpec):
    channel: Channel
    fl_path: Annotated[str, Field(min_length=1, pattern=r"^[^\x00]+$")]


class AutomationPoint(FileSpec):
    position_beats: Beat
    value: Normal
    tension: Annotated[float, Field(ge=-1, le=1)] = 0.0


class AutomationEdit(FileSpec):
    channel: Channel
    points: Annotated[list[AutomationPoint], Field(min_length=2)]


class PatternClip(FileSpec):
    kind: Literal["pattern"]
    track: Track
    start_beats: Beat
    length_beats: Length
    pattern: Pattern


class ChannelClip(FileSpec):
    kind: Literal["audio", "automation"]
    track: Track
    start_beats: Beat
    length_beats: Length
    channel: Channel


class ClipMove(FileSpec):
    index: Index
    track: Track
    start_beats: Beat


class TrackEdit(FileSpec):
    track: Track
    name: Name | None = None
    unlink: bool = False


class PlaylistEdit(FileSpec):
    arrangement: Annotated[int, Field(ge=0, le=65535)] = 0
    mode: Literal["merge", "replace"] = "merge"
    clips: list[Annotated[PatternClip | ChannelClip, Field(discriminator="kind")]] = (
        Field(default_factory=list)
    )
    moves: list[ClipMove] = Field(default_factory=list)
    remove: list[Index] = Field(default_factory=list)
    tracks: list[TrackEdit] = Field(default_factory=list)


class SongSpec(FileSpec):
    tempo_bpm: Annotated[float, Field(ge=10, le=999)] | None = None
    expected_source_sha256: (
        Annotated[str, Field(pattern=r"^[a-fA-F0-9]{64}$")] | None
    ) = None
    notes: list[NotesEdit] = Field(default_factory=list)
    pattern_names: list[PatternName] = Field(default_factory=list)
    sample_paths: list[AudioSample] = Field(default_factory=list)
    automation: list[AutomationEdit] = Field(default_factory=list)
    playlists: list[PlaylistEdit] = Field(default_factory=list)
