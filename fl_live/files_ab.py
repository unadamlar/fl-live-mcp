"""Publish an explicitly requested entry to an existing local A/B index."""

import fcntl
import hashlib
import json
import math
import os
import re
import stat
import tempfile
from pathlib import Path

from .files_audio import ABVersion, prepare_ab_entry


def _index_version(info: os.stat_result) -> tuple[int, ...]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _read_ab_index(path: Path) -> tuple[bytes, os.stat_result]:
    # Refuse symlinks so replacing the index has exactly the named destination.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f"Expected a regular tracks.js file: {path}")
        data = file.read()
        after = os.fstat(file.fileno())
    if _index_version(after) != _index_version(info):
        raise RuntimeError(f"A/B index changed while reading: {path}")
    return data, info


def _check_ab_entry(entry) -> bool:
    if (
        not isinstance(entry, dict)
        or not isinstance(entry.get("name"), str)
        or not entry["name"].strip()
    ):
        return False
    duration = entry.get("duration_s")
    if "duration_s" in entry and (
        type(duration) not in (int, float)
        or not math.isfinite(duration)
        or duration <= 0
    ):
        return False
    versions = entry.get("versions", [entry.get("old"), entry.get("neu")])
    if not isinstance(versions, list) or not versions:
        return False
    return all(
        isinstance(v, dict)
        and all(isinstance(v.get(key), str) and v[key] for key in ("label", "src"))
        and type(v.get("lufs")) in (int, float)
        and math.isfinite(v["lufs"])
        for v in versions
    )


def _index_entries(contents: str) -> tuple[int, list[dict]]:
    assignment = re.search(r"(?m)^[ \t]*window\.AB_PAIRS[ \t]*=[ \t]*", contents)
    if not assignment or any(
        line.strip() and not line.lstrip().startswith("//")
        for line in contents[: assignment.start()].splitlines()
    ):
        raise ValueError(
            "Expected tracks.js containing a window.AB_PAIRS JSON assignment"
        )
    start = assignment.end()
    while start < len(contents) and contents[start].isspace():
        start += 1
    try:
        entries, end = json.JSONDecoder().raw_decode(contents, idx=start)
    except json.JSONDecodeError as exc:
        raise ValueError("The A/B index does not contain a valid JSON array") from exc
    if (
        contents[end:].strip() not in ("", ";")
        or not isinstance(entries, list)
        or not all(_check_ab_entry(entry) for entry in entries)
    ):
        raise ValueError("Unexpected entry or JavaScript in the A/B index")
    return start, entries


def _replace_index(
    path: Path, original: bytes, info: os.stat_result, updated: bytes
) -> None:
    with tempfile.TemporaryDirectory(prefix=".ab-entry-", dir=path.parent) as temp:
        stage = Path(temp, "tracks.js")
        with stage.open("wb") as file:
            file.write(updated)
            os.fchmod(file.fileno(), stat.S_IMODE(info.st_mode))
            file.flush()
            os.fsync(file.fileno())
        # The directory lock coordinates calls to this tool. The version
        # check also detects outside edits made during preparation.
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
            current, current_info = _read_ab_index(path)
            if (
                _index_version(current_info) != _index_version(info)
                or current != original
            ):
                raise RuntimeError(f"A/B index changed during preparation: {path}")
            os.replace(stage, path)
        finally:
            os.close(directory)


def add_ab_entry(
    index_path: str,
    title: str,
    versions: list[ABVersion],
    duration_s: float | None = None,
    served_root: str | None = None,
    expected_index_sha256: str | None = None,
) -> dict:
    """Measure and explicitly prepend an entry to an existing local tracks.js."""
    path = Path(index_path).expanduser()
    if path.name != "tracks.js":
        raise ValueError("Choose the existing tracks.js for the A/B player")
    path = path.parent.resolve(strict=True) / path.name
    original, info = _read_ab_index(path)
    original_hash = hashlib.sha256(original).hexdigest()
    if (
        expected_index_sha256 is not None
        and original_hash != expected_index_sha256.lower()
    ):
        raise ValueError("The A/B index SHA-256 differs")
    contents = original.decode("utf-8")
    start, entries = _index_entries(contents)
    existing = [pair["name"].strip().casefold() for pair in entries]
    if len(set(existing)) != len(existing):
        raise ValueError("The A/B index already has duplicate entry names")
    if title.strip().casefold() in existing:
        raise ValueError(f"Duplicate A/B entry name: {title}")
    entry = prepare_ab_entry(title, str(path.parent), versions, duration_s, served_root)
    newline = "\r\n" if "\r\n" in contents else "\n"
    text = newline.join(
        "  " + line
        for line in json.dumps(entry, ensure_ascii=False, indent=2).splitlines()
    )
    updated = (
        contents[: start + 1]
        + newline
        + text
        + ("," if entries else "")
        + contents[start + 1 :]
    ).encode("utf-8")
    _replace_index(path, original, info, updated)
    return {
        "index_path": str(path),
        "previous_sha256": original_hash,
        "index_sha256": hashlib.sha256(updated).hexdigest(),
        "entry": entry,
    }
