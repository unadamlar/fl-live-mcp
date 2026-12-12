"""Read back automatic FL backups produced after a session-bound observation began."""

import hashlib
import json
import math
import os
import re
import secrets
import tempfile
import time
from pathlib import Path, PureWindowsPath
from typing import Annotated, Literal

from pydantic import Field

from . import windows as win
from .bridge import call, port
from .files_flp import ProjectImage
from .paths import wine_prefix
from .playlist_edit import Nonnegative, Positive, _edit, _revision, _source_header
from .playlist_records import records, selected_arrangement


def _watch_file():
    directory = (
        Path(os.environ.get("XDG_RUNTIME_DIR", Path.home() / ".cache")) / "fl-live-mcp"
    )
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    return directory / f"{port()}-autosave-watch.json"


def _load(path):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        raise ValueError(
            "No current autosave watch. Start one for the open project"
        ) from None


def _store(path, data):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as out:
        json.dump(data, out)
    os.replace(out.name, path)


def _project_name(session):
    match = re.fullmatch(
        r"(.+\.flp) - FL Studio 2026", session.title.strip(), re.IGNORECASE
    )
    if not match:
        raise ValueError(
            "Autosave inspection requires a named FLP in the FL Studio 2026 title"
        )
    return PureWindowsPath(match[1]).stem


def _reported_path(session, name):
    path = PureWindowsPath(session.run("last-backup").decode().strip())
    if (
        not re.fullmatch(r"[a-z]:", path.drive, re.IGNORECASE)
        or not path.is_absolute()
        or ".." in path.parts
    ):
        return None
    if not re.fullmatch(
        re.escape(name) + r" \(autosaved on [^()]+\)(?:_\d+)?\.flp",
        path.name,
        re.IGNORECASE,
    ):
        return None
    return (wine_prefix() / "dosdevices" / path.drive.lower()).joinpath(*path.parts[1:])


def _stamp(path):
    if path is None:
        return None
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return [str(path), stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]


def fl_playlist_watch_autosave(
    project_token: str,
    watch_id: str | None = None,
    wait_seconds: Annotated[int, Field(ge=0, le=60)] = 0,
) -> dict:
    """Start or poll a watch for the next automatic backup of the named open FL 2026 project. Returns the arrangement and exact clip IDs as of the backup. Never requests a project save. Poll a pending watch using its ID."""
    session = win._WindowSession.connect()
    name = _project_name(session)
    state = call("studio_session", {"_project_token": project_token})
    if state["project_token"] != project_token or state["loading"]:
        raise ValueError("The live project changed")
    path = _watch_file()
    if watch_id is None:
        watch = {
            "id": secrets.token_urlsafe(24),
            "token": project_token,
            "name": name,
            "initial": _stamp(_reported_path(session, name)),
            "history": call("studio_playlist_history"),
            "start_ns": time.time_ns(),
        }
        _store(path, watch)
    else:
        watch = _load(path)
        if (watch["id"], watch["token"], watch["name"]) != (
            watch_id,
            project_token,
            name,
        ):
            raise ValueError("This watch has expired or belongs to another project")
    end = time.monotonic() + wait_seconds
    while True:
        call("studio_session", {"_project_token": project_token})
        history = call("studio_playlist_history", {"_project_token": project_token})
        if history != watch["history"]:
            watch["history"] = history
            watch["stable_since_ns"] = time.time_ns()
            _store(path, watch)
        backup = _reported_path(session, name)
        stamp = _stamp(backup)
        if stamp and stamp != watch["initial"] and min(stamp[-2:]) > watch["start_ns"]:
            try:
                data = backup.read_bytes() if win._is_flp(backup) else None
            except FileNotFoundError:
                data = None
            if (
                data is not None
                and stamp == _stamp(backup)
                and backup == _reported_path(session, name)
            ):
                image = ProjectImage(backup, data)
                call("studio_session", {"_project_token": project_token})
                digest = hashlib.sha256(data).hexdigest()
                editable = (
                    history == call("studio_playlist_history")
                    and watch.get("stable_since_ns", watch["start_ns"]) < stamp[-2]
                )
                watch["observed"] = {
                    "editable": editable,
                    "path": str(backup.resolve()),
                    "sha256": digest,
                    "history": history,
                }
                _store(path, watch)
                return {
                    "status": "observed",
                    "usable_for_edit": editable,
                    "project_token": project_token,
                    "watch_id": watch["id"],
                    "snapshot_path": str(backup.resolve()),
                    "snapshot_sha256": digest,
                    "written_ns": stamp[-2],
                    "revision": _revision(image),
                    "ppq": image.ppq,
                    "active_arrangement": selected_arrangement(image),
                    "arrangements": [
                        {"index": i, "name": a.name}
                        for i, a in image.arrangements.items()
                    ],
                    "clips": [
                        dict(r.described(), selected=r.selected)
                        for r in records(image).values()
                    ],
                }
        remaining = end - time.monotonic()
        if remaining <= 0:
            return {
                "status": "pending",
                "project_token": project_token,
                "watch_id": watch["id"],
            }
        time.sleep(min(2, remaining))


class _AutomaticCheckpoints:
    def __init__(self, watch_id, token, session, timeout):
        self.session = session
        self.name = _project_name(session)
        self.timeout = timeout
        self.watch = _load(_watch_file())
        if (self.watch["id"], self.watch["token"], self.watch["name"]) != (
            watch_id,
            token,
            self.name,
        ):
            raise ValueError(
                "This watch belongs to another project or has been replaced"
            )
        if "observed" not in self.watch:
            raise ValueError("Wait for an observed autosave before editing")
        self.watch_id = watch_id
        self.first = True

    def read(self, token):
        if self.first:
            self.first = False
            observed = self.watch["observed"]
            if not observed["editable"]:
                raise ValueError(
                    "This backup predates the last observed history change"
                )
            if (
                call("studio_playlist_history", {"_project_token": token})
                != observed["history"]
            ):
                raise ValueError("Undo history changed after the observed backup")
            path = _reported_path(self.session, self.name)
            if path is None or str(path.resolve()) != observed["path"]:
                raise ValueError("FL now reports a different backup")
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != observed["sha256"]:
                raise ValueError("The inspected backup was replaced")
            image = ProjectImage(path, data)
            arrangement = image.arrangements[selected_arrangement(image)].name
            if sum(a.name == arrangement for a in image.arrangements.values()) != 1:
                raise ValueError("The current arrangement needs a unique name")
            _source_header(self.session, arrangement)
            return image
        # Always wait for a new FL write after the gesture. An old autosave
        # can retain both the same project name and the same session-local IDs.
        pending = fl_playlist_watch_autosave(token)
        deadline = time.monotonic() + self.timeout
        while (remaining := deadline - time.monotonic()) > 0:
            report = fl_playlist_watch_autosave(
                token, pending["watch_id"], min(30, math.ceil(remaining))
            )
            if report["status"] == "observed":
                if not report["usable_for_edit"]:
                    raise ValueError(
                        "Undo history changed while FL produced the checkpoint"
                    )
                self.watch_id = report["watch_id"]
                path = Path(report["snapshot_path"])
                data = path.read_bytes()
                if hashlib.sha256(data).hexdigest() != report["snapshot_sha256"]:
                    raise ValueError("FL replaced the checkpoint during the edit")
                return ProjectImage(path, data)
        raise RuntimeError(
            "No fresh automatic backup confirmed the last step. Inspect the Playlist before retrying."
        )


def fl_playlist_edit_unsaved(
    project_token: str,
    watch_id: str,
    revision: str,
    arrangement: Nonnegative,
    action: Literal["place", "move", "delete"],
    clip_id: Nonnegative | None = None,
    source_y: Nonnegative | None = None,
    track: Positive | None = None,
    tick: Nonnegative | None = None,
    destination_y: Nonnegative | None = None,
    pattern: Positive | None = None,
    channel: Nonnegative | None = None,
    remove_crossfade: bool = False,
    checkpoint_timeout_seconds: Annotated[int, Field(ge=10, le=960)] = 100,
) -> dict:
    """Edit a named open FL 2026 Playlist using FL's own automatic backups for exact readback. Supply an observed watch ID and revision. Set remove_crossfade=true only to delete one Audio Clip and clear its neighbour’s matching fade. Each intermediate edit or selection needs a fresh automatic backup, which can take the configured autosave interval. A timeout can leave a partial edit. Never requests a project save."""
    checkpoints = _AutomaticCheckpoints(
        watch_id,
        project_token,
        win._WindowSession.connect(),
        checkpoint_timeout_seconds,
    )
    return _edit(
        checkpoints,
        project_token,
        revision,
        arrangement,
        action,
        clip_id,
        source_y,
        track,
        tick,
        destination_y,
        pattern,
        channel,
        remove_crossfade,
    )


def fl_playlist_edit_group_unsaved(
    project_token: str,
    watch_id: str,
    revision: str,
    arrangement: Nonnegative,
    group: Positive,
    clip_id: Nonnegative,
    action: Literal["move", "delete"],
    track: Positive | None = None,
    tick: Nonnegative | None = None,
    checkpoint_timeout_seconds: Annotated[int, Field(ge=10, le=960)] = 100,
) -> dict:
    """Move or delete an entire group using an observed FL 2026 automatic backup. Supply a visible member as the anchor. Every selection and edit needs a new automatic backup. A timeout may leave a partial edit. Never requests a project save."""
    from .playlist_group import _group

    target = _AutomaticCheckpoints(
        watch_id,
        project_token,
        win._WindowSession.connect(),
        checkpoint_timeout_seconds,
    )
    return _group(
        target,
        project_token,
        revision,
        arrangement,
        group,
        clip_id,
        action,
        track,
        tick,
    )


def fl_rollback_playlist_edit_unsaved(
    project_token: str,
    watch_id: str,
    undo_receipt: str,
    checkpoint_timeout_seconds: Annotated[int, Field(ge=10, le=960)] = 100,
) -> dict:
    """Undo the last verified unsaved Playlist edit using the returned receipt and observed watch. Each undo waits for a new automatic backup. Inspect on timeout. Never requests a project save."""
    from .playlist_undo import _rollback

    target = _AutomaticCheckpoints(
        watch_id,
        project_token,
        win._WindowSession.connect(),
        checkpoint_timeout_seconds,
    )
    return _rollback(target, project_token, undo_receipt)
