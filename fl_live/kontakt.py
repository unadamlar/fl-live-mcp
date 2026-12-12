"""Find installed instruments and load an NKI in a new Kontakt 7 channel."""

import os
import time
from pathlib import Path
from typing import Annotated

from pydantic import Field

from . import studio, windows
from .bridge import call


def _root():
    root = Path(
        os.environ.get("FL_LIVE_KONTAKT_ROOT") or Path.home() / "Plugins/Kontakt 7"
    )
    root = root.expanduser().resolve()
    if not root.is_dir():
        raise ValueError("Set FL_LIVE_KONTAKT_ROOT to the Kontakt instruments folder")
    return root


def _instrument(root, relative):
    item = Path(relative)
    if item.is_absolute() or ".." in item.parts or "\\" in relative:
        raise ValueError("Use the relative instrument path from fl_kontakt_library")
    path = (root / item).resolve(strict=True)
    if (
        not path.is_relative_to(root)
        or path.suffix.casefold() != ".nki"
        or not path.is_file()
    ):
        raise ValueError("Choose an NKI file inside the instrument folder")
    return path


def fl_kontakt_library(
    query: str = "",
    start: Annotated[int, Field(ge=0)] = 0,
    limit: Annotated[int, Field(ge=1, le=128)] = 48,
) -> dict:
    """List local NKI files under FL_LIVE_KONTAKT_ROOT (default ~/Plugins/Kontakt 7). Filter by words in the relative path. File presence cannot confirm authorization or sample availability."""
    root = _root()
    words = query.casefold().split()
    matches = sorted(
        (
            str(p.relative_to(root))
            for p in root.rglob("*.nki", case_sensitive=False)
            if p.is_file()
            and p.resolve().is_relative_to(root)
            and all(w in str(p.relative_to(root)).casefold() for w in words)
        ),
        key=str.casefold,
    )
    end = start + limit
    return {
        "total": len(matches),
        "instruments": matches[start:end],
        "next_start": end if end < len(matches) else None,
    }


def _line(image, box):
    part = image.crop(box)
    enlarged = part.resize((part.width * 3, part.height * 3))
    return " ".join(w.text for row in windows._ocr(enlarged, 7) for w in row).strip()


def _scale(image):
    # The English Kontakt 7 factory browser has an icon-only Files button.
    # Require the disk shape and two independent browser labels at the same scale.
    for scale in (1.0, 2 / 3):

        def at(x, y, scale=scale):
            return sum(image.getpixel((round(x * scale), round(y * scale))))

        if image.width < 600 * scale or image.height < 210 * scale:
            continue
        if not (
            min(at(296, 28), at(306, 28), at(313, 28))
            > max(at(288, 28), at(321, 28), at(306, 42)) + 140
        ):
            continue

        def label(box, scale=scale):
            return _line(image, tuple(round(n * scale) for n in box))

        if (
            label((35, 90, 330, 132)).endswith("Search")
            and label((35, 166, 157, 196)) == "Sound Type"
        ):
            return scale
    raise RuntimeError(
        "Cannot verify the empty Kontakt 7 browser layout and Files icon"
    )


def _scope(channel, token):
    state = call("studio_session", {"_project_token": token})
    rack = call("studio_rack", {})
    if (
        state["popup"]
        or rack["count"] != channel + 1
        or rack["plugin"] != "Kontakt 7"
        or state["focused"].split("\ue5a0", 1)[0] != rack["last"]
        or not rack["last"].startswith("Kontakt 7")
    ):
        raise RuntimeError("The new Kontakt 7 channel or its editor lost focus")


def _load(session, channel, token, path, expected):
    _scope(channel, token)
    windows._wait_for(
        lambda: session.run("kontakt-state") == b"editor", 8, "the new Kontakt editor"
    )
    time.sleep(0.6)
    image = session.capture("kontakt-view")
    scale = _scale(image)

    def scaled(n):
        return round(n * scale)

    session.point("kontakt-click", image, scaled(305), scaled(28))
    time.sleep(0.35)
    menu = session.capture("kontakt-view")
    label = (
        (190, 85, 221, 104)
        if scale == 2 / 3
        else tuple(map(scaled, (283, 125, 380, 160)))
    )
    if (
        image.size != menu.size
        or _line(menu, label).rstrip(".…") != "Load"
        or (scale == 2 / 3 and _line(menu, (189, 108, 284, 130)) != "Load recent")
    ):
        raise RuntimeError("Could not verify Load in the Kontakt Files menu")
    _scope(channel, token)
    session.point("kontakt-click", menu, scaled(312), scaled(143))
    windows._wait_for(
        lambda: session.run("kontakt-state") == b"load", 5, "the Kontakt Load dialog"
    )
    session.run("kontakt-load", windows._wine_path(path))
    deadline = time.monotonic() + 35
    last = ""
    while time.monotonic() < deadline:
        time.sleep(0.5)
        if session.run("kontakt-state") != b"editor":
            continue
        panel = session.capture("kontakt-view")
        title = _line(panel, tuple(map(scaled, (121, 78, 448, 106))))
        if title == expected and last == title:
            _scope(channel, token)
            return title
        last = title
    raise RuntimeError(
        f"Kontakt did not confirm the requested instrument header. Last read {last!r}"
    )


def fl_add_kontakt_instrument(
    instrument: str, project_token: str, expected_title: str | None = None
) -> dict:
    """Insert a new Kontakt 7 VST3 channel and load a local NKI by relative path from fl_kontakt_library. Requires the English default browser, all earlier Kontakt editors closed and a visible toolbar. The expected rack title defaults to the filename stem. Failure can leave a new channel or dialog. Inspect before retrying. Never saves the project."""
    path = _instrument(_root(), instrument)
    windows._wine_path(path)
    expected = path.stem if expected_title is None else expected_title.strip()
    if not expected or len(expected) > 80 or any(ord(c) < 32 for c in expected):
        raise ValueError("Supply the expected single-line instrument title")
    session = windows._WindowSession.connect()
    state = call("studio_session", {"_project_token": project_token})
    if state["project_token"] != project_token or state["loading"] or state["popup"]:
        raise ValueError("Check the open project and close existing menus")
    windows._require_idle_project()
    if session.run("kontakt-count") != b"0":
        raise ValueError(
            "Close other Kontakt 7 editors before inserting a new instrument"
        )
    inserted = studio.fl_insert_plugin("Generators/VST3/Kontakt 7.fst")
    channel = inserted["channel"]
    try:
        title = _load(session, channel, project_token, path, expected)
    except (RuntimeError, ValueError, OSError) as exc:
        raise RuntimeError(
            f"Kontakt 7 was inserted on channel {channel}. Inspect the instrument and dialogs before retrying. {exc}"
        ) from exc
    return {
        **inserted,
        "instrument": instrument,
        "rack_title": title,
        "verified_by": "Kontakt rack header and FL channel identity",
    }


def register(mcp):
    mcp.tool(fl_kontakt_library, annotations={"readOnlyHint": True})
    mcp.tool(fl_add_kontakt_instrument)
