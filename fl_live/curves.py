"""Read and replace live automation envelopes using FL's own state dialogs."""

import math
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import time
from typing import Annotated

from pydantic import Field

from . import windows as win
from .bridge import call
from .files_spec import AutomationPoint
from .studio import _key, _ocr_line, _wait

HELPER = Path(__file__).resolve().parents[1] / "native/fl-curve-window.exe"
RECORD = struct.Struct("<ddfI")


def _decode(data):
    if len(data) < 48 or struct.unpack_from("<II", data) != (4, 3):
        raise ValueError("Unrecognized FL envelope header")
    count = struct.unpack_from("<I", data, 8)[0]
    if len(data) != 48 + count * RECORD.size or count > 100000:
        raise ValueError("Unsupported FL envelope layout")
    position = 0.0
    points = []
    for delta, value, tension, flags in RECORD.iter_unpack(data[12:-36]):
        position += delta
        if not all(map(math.isfinite, (position, value, tension))):
            raise ValueError("Invalid automation data")
        points.append(
            dict(position_beats=position, value=value, tension=tension, flags=flags)
        )
    return points


def _encode(original, points):
    _decode(original)
    if (
        len(points) < 2
        or points[0].position_beats != 0
        or points[-1].position_beats <= 0
    ):
        raise ValueError("Start at beat 0 and end after beat 0")
    result = bytearray(original[:8] + struct.pack("<I", len(points)))
    previous = 0.0
    for i, point in enumerate(points):
        pos = point.position_beats
        if not previous <= pos <= 100000:
            raise ValueError("Positions must be nondecreasing and within 100000 beats")
        result.extend(
            RECORD.pack(
                pos - previous, point.value, point.tension, 0x02000000 if i else 0
            )
        )
        previous = pos
    return bytes(result) + original[-36:]


def _native(session, action, arg):
    env = dict(os.environ, WINEPREFIX=str(win._wine_prefix()), WINEDEBUG="-all")
    proc = subprocess.run(
        [
            os.environ.get("FL_LIVE_WINE", "wine"),
            str(HELPER),
            action,
            session.hwnd,
            session.pid,
            arg,
        ],
        env=env,
        capture_output=True,
        timeout=6,
    )
    if proc.returncode:
        raise RuntimeError(
            f"Could not verify the FL automation {action} window. Inspect the editor and any open dialog."
        )


def _selected_state_action(image, label):
    # The disk icon in the Save row interrupts its highlight at the left.
    # Find the right edge of the first column and read the selected text
    # inside it, leaving the icon gutter out.
    from collections import Counter

    g = image.convert("L")
    edges = [
        x
        for x in range(90, g.width - 1)
        if max(g.getpixel((x, y)) for y in range(3, g.height - 3)) < 80
    ]
    edge = edges[0] if edges else g.width - 2
    x = edge - 6
    vals = [g.getpixel((x, y)) for y in range(g.height)]
    normal = Counter(vals).most_common(1)[0][0]
    found = []
    y = 2
    while y < g.height - 2:
        top = y
        bg = vals[y]
        while y < g.height - 2 and vals[y] == bg:
            y += 1
        if normal - bg >= 60 and 17 <= y - top <= 60:
            found.append(_ocr_line(image.crop((25, top + 1, edge - 4, y - 1))))
    if len(found) != 1 or _key(found[0]) != _key(label):
        raise RuntimeError(
            f"Expected highlighted {label!r}, read {found}. No item confirmed."
        )


def _transfer(session, title, path, save):
    _native(session, "menu", title)
    _wait(session.count_popups, lambda n: n == 1)
    session.popup_key("down", repeat=2 if save else 1)
    time.sleep(0.15)
    _selected_state_action(
        session.capture_popup(), "Save state file" if save else "Open state file"
    )
    session.popup_key("return")
    time.sleep(0.35)
    _native(session, "save" if save else "open", "Z:" + str(path).replace("/", "\\"))
    if save:
        _wait(lambda: path.stat().st_size if path.exists() else 0, lambda n: n >= 48)
    time.sleep(0.25)


def _session(channel):
    if (win._wine_prefix() / "dosdevices/z:").resolve() != Path("/"):
        raise ValueError(
            "This Wine prefix needs Z: mapped to / for temporary envelope data"
        )
    title = call("studio_curve", dict(channel=channel, show=True))["title"]
    _wait(
        lambda: call("studio_curve", dict(channel=channel)),
        lambda r: r["title"] == title and r["focused"],
    )
    return win._WindowSession.connect(), title


def fl_read_curve(
    channel: int, start: int = 0, limit: Annotated[int, Field(ge=1, le=128)] = 64
) -> dict:
    """Read live automation points in beats from clip start. Uses the FL envelope editor and a temporary state export. Flags are FL's raw segment shape bits."""
    if start < 0:
        raise ValueError("start must be nonnegative")
    session, title = _session(channel)
    with tempfile.TemporaryDirectory(prefix="fl-curve-") as directory:
        path = Path(directory).resolve() / "read.fnv"
        _transfer(session, title, path, True)
        points = _decode(path.read_bytes())
        return dict(
            channel=channel,
            name=title,
            total=len(points),
            points=points[start : start + limit],
            next_start=start + limit if start + limit < len(points) else None,
        )


def fl_set_curve(
    channel: int,
    points: Annotated[list[AutomationPoint], Field(min_length=2, max_length=8192)],
    expected_name: str,
) -> dict:
    """Replace the entire live automation envelope with single-curve segments and verify by re-export. Times are beats from clip start. Tension belongs to the segment ending at each point. All playlist instances of the channel share the edit. Does not move or resize playlist placements."""
    session, title = _session(channel)
    if title != expected_name:
        raise ValueError("Automation channel name changed")
    with tempfile.TemporaryDirectory(prefix="fl-curve-") as directory:
        root = Path(directory).resolve()
        before, new, after = [root / (s + ".fnv") for s in ("before", "new", "after")]
        _transfer(session, title, before, True)
        new.write_bytes(_encode(before.read_bytes(), points))
        if call("studio_curve", dict(channel=channel))["title"] != title:
            raise RuntimeError("Automation channel changed")
        _transfer(session, title, new, False)
        _transfer(session, title, after, True)
        got = _decode(after.read_bytes())
        want = _decode(new.read_bytes())
        verified = len(got) == len(want) and all(
            all(abs(a[k] - b[k]) < 1e-5 for k in ("position_beats", "value", "tension"))
            and (a["flags"] & 0xFF) == (b["flags"] & 0xFF)
            for a, b in zip(got, want)
        )
        return dict(
            channel=channel,
            name=title,
            verified=verified,
            points_read=len(got),
            detail="FL re-export matched"
            if verified
            else "FL may have changed the curve. Inspect fl_read_curve before retrying.",
        )


def register(mcp):
    mcp.tool(fl_read_curve)
    mcp.tool(fl_set_curve, annotations={"destructiveHint": True})
