"""Inspect a live Piano Roll through FL's native score export."""

import hashlib
import json
import os
import secrets
import struct
import tempfile
import time
from collections import defaultdict
from pathlib import Path
from typing import Annotated

from flpkit.codec import Stream, chunks
from flpkit.formats.notes import NOTE_STRUCT
from pydantic import BaseModel, ConfigDict, Field

from . import notes
from . import windows as win
from .bridge import call, port
from .curves import _selected_state_action

FIELDS = (
    "tick",
    "flags",
    "channel",
    "duration",
    "pitch",
    "group",
    "fine_pitch",
    "aux",
    "release",
    "color",
    "pan",
    "velocity",
    "mod_x",
    "mod_y",
)


class NoteReplacement(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    index: int = Field(ge=0)
    pitch: int | None = Field(default=None, ge=0, le=127)
    tick: int | None = Field(default=None, ge=0, le=1_000_000)
    duration: int | None = Field(default=None, ge=1, le=1_000_000)
    velocity: int | None = Field(default=None, ge=1, le=127)


def _records(data, ppq):
    header, stream = chunks(data)
    if (
        len(header) != 6
        or struct.unpack_from("<H", header)[0] != 16
        or int.from_bytes(header[4:6], "little") != ppq
    ):
        raise ValueError("Unexpected FL score format or resolution")
    stream_start = 16 + len(header)
    if stream_start + len(stream) != len(data):
        raise ValueError("Unexpected trailing score data")
    blocks = [(off, n) for tag, off, n in Stream(stream) if tag == 224]
    if not blocks:
        return [], None
    if len(blocks) != 1:
        raise ValueError("Ambiguous score note blocks")
    off, n = blocks[0]
    if n % NOTE_STRUCT.size or n > 10000 * NOTE_STRUCT.size:
        raise ValueError("Unsupported score note block")
    return list(NOTE_STRUCT.iter_unpack(stream[off : off + n])), stream_start + off


def _transfer(session, address, path, save):
    notes._scope(address)
    image = notes._capture(session, "capture-piano")
    notes._native(
        session,
        "piano-menu",
        image.width,
        image.height,
        min(27, round(image.height * 0.75)),
        image.height // 2,
    )
    win._wait_for(lambda: session.count_popups() in (1, 2), 3, "the Piano Roll menu")
    if session.count_popups() == 2:
        session.popup_key("escape", 2)
        win._wait_for(
            lambda: session.count_popups() == 1, 3, "the Piano Roll parent menu"
        )
    win._navigate_popup_item(session, "File")
    session.popup_key("right")
    win._wait_for(lambda: session.count_popups() == 2, 3, "the score file menu")
    wanted = "Save score as" if save else "Open score"
    for _ in range(10):
        try:
            _selected_state_action(session.capture_popup(2), wanted)
        except RuntimeError:
            session.popup_key("down", 2)
            time.sleep(0.08)
            continue
        break
    else:
        raise RuntimeError(f"Could not confirm {wanted!r} in the Piano Roll")
    notes._scope(address)
    session.popup_key("return", 2)
    time.sleep(0.35)
    notes._native(session, "score-save" if save else "score-open", win._wine_path(path))
    win._wait_for(
        lambda: session.run("studio-ready") == b"1", 5, "FL to close the score dialog"
    )
    if save:
        win._wait_for(path.is_file, 3, "FL to export the score")
    notes._scope(address)


def _target(channel, pattern, token):
    address = {"channel": channel, "pattern": pattern}
    if token is not None:
        address["_project_token"] = token
    target = notes._scope(address, open_editor=True)
    address.update(
        _project_token=target["project_token"],
        expected_channel_name=target["channel_name"],
    )
    return win._WindowSession.connect(), address, target


def _revision(data, address):
    identity = (address["_project_token"], address["channel"], address["pattern"])
    return hashlib.sha256(repr(identity).encode() + b"\x00" + data).hexdigest()


def fl_inspect_piano_notes(
    channel: Annotated[int, Field(ge=0)],
    pattern: Annotated[int, Field(ge=1)],
    start: Annotated[int, Field(ge=0)] = 0,
    limit: Annotated[int, Field(ge=1, le=512)] = 128,
    project_token: str | None = None,
) -> dict:
    """Export the current channel's score without saving the project. Return indexed notes with raw FL properties and a revision for bounded replacement."""
    session, address, target = _target(channel, pattern, project_token)
    with tempfile.TemporaryDirectory(prefix="fl-score-") as directory:
        path = Path(directory) / "score.fsc"
        _transfer(session, address, path, True)
        data = path.read_bytes()
    rows, _ = _records(data, target["ppq"])
    return {
        "project_token": target["project_token"],
        "channel": channel,
        "pattern": pattern,
        "ppq": target["ppq"],
        "total": len(rows),
        "revision": _revision(data, address),
        "notes": [
            dict(index=i, **dict(zip(FIELDS, rows[i])))
            for i in range(start, min(len(rows), start + limit))
        ],
        "next_start": start + limit if start + limit < len(rows) else None,
    }


def _patched(data, ppq, edits):
    rows, offset = _records(data, ppq)
    result = bytearray(data)
    seen = set()
    for edit in edits:
        changes = edit.model_dump(exclude_none=True, exclude={"index"})
        if not changes or edit.index in seen or edit.index >= len(rows):
            raise ValueError(
                "Each replacement needs a different existing index and at least one note field"
            )
        seen.add(edit.index)
        values = dict(zip(FIELDS, rows[edit.index]))
        values.update(changes)
        if values["tick"] + values["duration"] > 1_000_000:
            raise ValueError("Note end exceeds the supported tick range")
        NOTE_STRUCT.pack_into(
            result, offset + edit.index * NOTE_STRUCT.size, *(values[k] for k in FIELDS)
        )
    return bytes(result)


def fl_replace_piano_notes(
    channel: Annotated[int, Field(ge=0)],
    pattern: Annotated[int, Field(ge=1)],
    project_token: str,
    revision: str,
    edits: Annotated[list[NoteReplacement], Field(min_length=1, max_length=512)],
) -> dict:
    """Replace specified fields of up to 512 existing notes from fl_inspect_piano_notes. Require the exact inspected score revision. Import and re-export the channel score without saving the project."""
    return _replace(channel, pattern, project_token, revision, edits)


def _receipt_file():
    root = (
        Path(os.environ.get("XDG_RUNTIME_DIR", Path.home() / ".cache")) / "fl-live-mcp"
    )
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return root / f"{port()}-score-undo.json"


def _inverse(original, expected, actual, edits):
    # FL sorts on import. Match by every note attribute, consuming duplicate
    # indices exactly once, including when several notes become identical.
    indices = defaultdict(list)
    for i, row in enumerate(actual):
        indices[row].append(i)
    inverse = []
    for edit in edits:
        i = edit.index
        if original[i] == expected[i]:
            continue
        fields = {k: a for k, a, b in zip(FIELDS, original[i], expected[i]) if a != b}
        inverse.append(NoteReplacement(index=indices[expected[i]].pop(), **fields))
    return inverse


def _replace(channel, pattern, project_token, revision, edits, receipt=None):
    session, address, target = _target(channel, pattern, project_token)
    with tempfile.TemporaryDirectory(prefix="fl-score-") as directory:
        p = Path(directory)
        before = p / "before.fsc"
        _transfer(session, address, before, True)
        data = before.read_bytes()
        if _revision(data, address) != revision:
            raise ValueError("The score changed. Inspect the notes again")
        expected = _patched(data, target["ppq"], edits)
        if receipt is not None:
            if call("studio_playlist_history") != receipt["history"]:
                raise ValueError("FL undo history changed after this score edit")
            _receipt_file().unlink()
        if expected != data:
            update = p / "update.fsc"
            update.write_bytes(expected)
            try:
                _transfer(session, address, update, False)
                after = p / "after.fsc"
                _transfer(session, address, after, True)
                actual = after.read_bytes()
                _records(actual, target["ppq"])
            except Exception as exc:
                raise RuntimeError(
                    "Note replacement may have applied. Inspect the channel score before retrying"
                ) from exc
        else:
            actual = data
        expected_rows, offset = _records(expected, target["ppq"])
        actual_rows, actual_offset = _records(actual, target["ppq"])
        # FL can reorder notes by their new positions during import.
        size = len(expected_rows) * NOTE_STRUCT.size
        verified = (
            sorted(expected_rows) == sorted(actual_rows)
            and offset == actual_offset
            and expected[:offset] == actual[:actual_offset]
            and expected[offset + size :] == actual[actual_offset + size :]
        )
        result = {
            "verified": verified,
            "changed": actual != data,
            "total": len(actual_rows),
            "revision": _revision(actual, address),
            "channel": channel,
            "pattern": pattern,
        }
        if verified and actual != data and receipt is None:
            original, _ = _records(data, target["ppq"])
            try:
                inverse = _inverse(original, expected_rows, actual_rows, edits)
            except ValueError:
                return dict(
                    result,
                    undo_warning="Original values exceed bounded replacement limits.",
                )
            record = {
                "id": secrets.token_urlsafe(24),
                "project": project_token,
                "channel": channel,
                "pattern": pattern,
                "revision": result["revision"],
                "history": call("studio_playlist_history"),
                "edits": [e.model_dump(exclude_none=True) for e in inverse],
            }
            path = _receipt_file()
            with tempfile.NamedTemporaryFile(
                mode="w", dir=path.parent, delete=False
            ) as out:
                json.dump(record, out)
            os.replace(out.name, path)
            result["undo_receipt"] = record["id"]
        return result


def fl_rollback_piano_notes(project_token: str, undo_receipt: str) -> dict:
    """Reverse the latest verified bounded note replacement in this project. Requires the same score revision and history. Re-export and verify without saving the project."""
    try:
        record = json.loads(_receipt_file().read_text())
    except FileNotFoundError:
        raise ValueError("No unused score receipt") from None
    if (record["id"], record["project"]) != (undo_receipt, project_token):
        raise ValueError("No matching score receipt for this project")
    if (
        call("studio_playlist_history", {"_project_token": project_token})
        != record["history"]
    ):
        raise ValueError("FL undo history changed after this score edit")
    return _replace(
        record["channel"],
        record["pattern"],
        project_token,
        record["revision"],
        [NoteReplacement.model_validate(e) for e in record["edits"]],
        record,
    )


def register(mcp):
    mcp.tool(fl_inspect_piano_notes)
    mcp.tool(fl_replace_piano_notes)
    mcp.tool(fl_rollback_piano_notes)
