"""One session-local undo receipt for the most recent verified Playlist edit."""

import hashlib
import json
import os
import secrets
import tempfile
import time
from pathlib import Path

from .bridge import call, port
from .playlist_records import _sources, records, selected_arrangement


def _fingerprint(image):
    digest = hashlib.sha256()
    rows = records(image)
    stacks = {}
    for key, row in rows.items():
        spec = row.described()
        stacks.setdefault(
            (key[0], spec["track"], spec["tick"], spec["length"]), []
        ).append(row.clip_id)
    for k in sorted(rows):
        digest.update(repr(k).encode() + rows[k].raw)
    metadata = (
        image.ppq,
        selected_arrangement(image),
        [(i, m.name) for i, m in image.arrangements.items()],
        sorted(stacks.items()),
        _sources(image),
    )
    digest.update(repr(metadata).encode())
    return digest.hexdigest()


def _receipt_file():
    directory = (
        Path(os.environ.get("XDG_RUNTIME_DIR", Path.home() / ".cache")) / "fl-live-mcp"
    )
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    return directory / f"{port()}-playlist-undo.json"


def _cursor(state):
    # FL tracks the undo distance from the tip separately from the ring position.
    return state["count"] - state["last"]


def attach(result, before, after, start, token, path):
    if not result["verified"]:
        return result
    history = call("studio_playlist_history")
    if _cursor(history) <= _cursor(start):
        return result
    receipt = {
        "id": secrets.token_urlsafe(24),
        "project": token,
        "path": str(path) if path is not None else None,
        "before": _fingerprint(before),
        "after": _fingerprint(after),
        "floor": _cursor(start),
        "history": history,
    }
    target = _receipt_file()
    with tempfile.NamedTemporaryFile(mode="w", dir=target.parent, delete=False) as out:
        json.dump(receipt, out)
    os.replace(out.name, target)
    return dict(result, undo_receipt=receipt["id"])


def fl_rollback_playlist_edit_and_save(
    path: str, project_token: str, undo_receipt: str
) -> dict:
    """With explicit save permission, undo the last verified Playlist edit. Requires its receipt in the same project and unmodified undo history. Verify restoration against clip records and sources."""
    from .playlist_edit import _path

    return _rollback(_path(path), project_token, undo_receipt)


def _rollback(path, project_token, undo_receipt):
    from .playlist_edit import _checkpoint, _revision

    def location(image):
        if isinstance(path, Path):
            return {"saved_path": str(path)}
        return {"watch_id": path.watch_id, "snapshot_path": str(image.path.resolve())}

    target = _receipt_file()
    try:
        receipt = json.loads(target.read_text())
    except FileNotFoundError:
        raise ValueError("No unused Playlist undo receipt for this session") from None
    if (receipt["id"], receipt["project"], receipt["path"]) != (
        undo_receipt,
        project_token,
        str(path) if isinstance(path, Path) else None,
    ):
        raise ValueError("No matching last Playlist edit receipt for this project")
    image = _checkpoint(path, project_token)
    state = call("studio_playlist_history")
    if state != receipt["history"] or _fingerprint(image) != receipt["after"]:
        raise ValueError("Playlist or undo history changed after this edit")
    target.unlink()
    steps = 0
    while _cursor(state) > receipt["floor"]:
        call("studio_playlist_undo_step", {"expected": state})
        time.sleep(0.15)
        image = _checkpoint(path, project_token)
        steps += 1
        if _fingerprint(image) == receipt["before"]:
            return {
                "verified": True,
                "steps": steps,
                "revision": _revision(image),
                **location(image),
            }
        next_state = call("studio_playlist_history")
        if (
            _cursor(next_state) != _cursor(state) - 1
            or next_state["count"] != state["count"]
        ):
            break
        state = next_state
    return {
        "verified": False,
        "steps": steps,
        "revision": _revision(image),
        **location(image),
        "detail": "FL undo did not restore the recorded Playlist. Inspect before continuing.",
    }
