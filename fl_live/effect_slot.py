"""Insert a favorite effect through an explicitly addressed empty Mixer slot."""

import json
import os
import secrets
import tempfile
import time
from itertools import groupby
from typing import Annotated

from pydantic import Field

from . import windows as win
from .bridge import call, port
from .notes import _ocr_text
from .playlist_undo import _receipt_file as playlist_receipt
from .studio import _key, _wait


def _columns(menu):
    dark = [
        x
        for x in range(menu.width)
        if max(sum(menu.getpixel((x, y))) for y in range(3, menu.height - 3, 3)) < 250
    ]
    edges = [0]
    for _, values in groupby(enumerate(dark), key=lambda pair: pair[1] - pair[0]):
        edge = list(values)[-1][1] + 1
        if edge - edges[-1] > 40 and menu.width - edge > 40:
            edges.append(edge)
    return list(zip(edges, edges[1:] + [menu.width]))


def _target(menu, name, columns):
    matches = []
    for i, (left, right) in enumerate(columns):
        image = menu.crop((left + 5, 0, right - 3, menu.height))
        for row in win._ocr(image.resize((image.width * 2, image.height * 2)), 6):
            if " ".join(w.text for w in row) == name:
                matches.append((i, row[0].center_y // 2))
    if len(matches) != 1:
        raise ValueError(f"Expected one visible favorite effect named {name!r}")
    return matches[0]


def _highlight(menu, columns):
    for i, (left, right) in enumerate(columns):
        x = left + 5
        for dark, rows in groupby(
            range(3, menu.height - 3), key=lambda y: sum(menu.getpixel((x, y))) < 345
        ):
            if dark:
                ys = list(rows)
                if 15 <= len(ys) <= 60:
                    return i, (ys[0] + ys[-1]) // 2
    return None


def fl_insert_mixer_effect(
    name: str,
    mixer: Annotated[int, Field(ge=0)],
    slot: Annotated[int, Field(ge=0, le=9)],
    project_token: str | None = None,
) -> dict:
    """Load one uniquely named favorite from the English Mixer slot Select menu. Specify an empty slot and mixer insert; works on buses with no instrument. Use the exact menu label."""
    if not name.strip() or name.casefold() in {
        "more plugins...",
        "plugin database",
        "simple",
        "categories",
        "tree",
    }:
        raise ValueError("Supply the name of a favorite effect")
    args = {"track": mixer}
    if project_token is not None:
        args["_project_token"] = project_token
    before = call("studio_mixer_slot_target", dict(args, focus=True))
    if before["slots"][slot] is not None:
        raise ValueError("The chosen effect slot is occupied")
    checkpoint = None
    if name == "Fruity Balance" and project_token:
        chain = _chain(mixer, project_token)
        if chain["next_start"] is None:
            checkpoint = chain, call("studio_playlist_history")
    session = win._WindowSession.connect()
    panel = session.capture("mixer-slots")
    height = panel.height / 10
    y = round((slot + 0.5) * height)
    caption = panel.crop(
        (
            round(height),
            int(slot * height) + 2,
            min(panel.width, round(3.2 * height)),
            int((slot + 1) * height) - 2,
        )
    )
    if _ocr_text(caption, 7).strip() != f"Slot {slot + 1}":
        raise RuntimeError("Could not verify the empty Mixer slot label")
    session.point("mixer-slot-menu", panel, round(height * 0.45), y)
    win._wait_for(lambda: session.count_popups() == 1, 3, "the effect slot menu")
    win._navigate_popup_item(session, "Select")
    session.popup_key("right")
    win._wait_for(lambda: session.count_popups() == 2, 3, "the favorite effects menu")
    try:
        menu = session.capture_popup(2)
        columns = _columns(menu)
        column, y = _target(menu, name, columns)
        for _ in range(menu.height // 12 + len(columns) + 2):
            current = session.capture_popup(2)
            if current.size != menu.size:
                raise RuntimeError("The effect menu changed")
            selected = _highlight(current, columns)
            if selected is None:
                key = "down"
            else:
                col, row_y = selected
                if col == column and abs(y - row_y) < 6:
                    left, right = columns[col]
                    gray = current.crop((left + 20, row_y - 13, right - 3, row_y + 14))
                    if _key(_ocr_text(gray, 7)) != _key(name):
                        raise RuntimeError("The highlighted effect name differs")
                    break
                key = (
                    ("right" if col < column else "left")
                    if col != column
                    else ("down" if row_y < y else "up")
                )
            session.popup_key(key, 2)
            time.sleep(0.04)
        else:
            raise RuntimeError("Could not highlight the requested effect")
        if call("studio_mixer_slot_target", args) != before:
            raise RuntimeError("The Mixer slots changed before insertion")
        session.popup_key("return", 2)
    except Exception:
        for i in (2, 1):
            if session.count_popups() == i:
                session.popup_key("escape", i)
                time.sleep(0.1)
        raise
    after = _wait(
        lambda: call("studio_rack", {"track": mixer}, timeout=35),
        lambda r: r != before,
        seconds=35,
    )
    changed = [i for i in range(10) if after["slots"][i] != before["slots"][i]]
    result = {
        "verified": changed == [slot]
        and _key(after["slots"][slot] or "") == _key(name),
        "mixer": mixer,
        "slot": slot,
        "changed_slots": changed,
        "plugin": after["slots"][slot],
        "chain_enabled": after["enabled"],
    }
    if checkpoint and result["verified"]:
        _attach(result, project_token, *checkpoint)
    return result


def _receipt_file():
    return playlist_receipt().with_name(f"{port()}-effect-undo.json")


def _chain(mixer, token):
    return call("live_effects", {"index": mixer, "limit": 10, "_project_token": token})


def _values(mixer, slot):
    page = call("live_params", {"index": mixer, "slot": slot, "limit": 2})
    if page["plugin"] == "Fruity Balance" and page["total"] == len(page["items"]) == 2:
        return [v["normalized"] for v in page["items"]]
    return None


def _attach(result, token, before, start):
    mixer, slot = result["mixer"], result["slot"]
    after = _chain(mixer, token)
    values = _values(mixer, slot)
    # OnRefresh can arrive a MIDI turn after the new slot becomes visible.
    deadline = time.monotonic() + 1
    history = call("studio_playlist_history")
    while history["generation"] == start["generation"] and time.monotonic() < deadline:
        time.sleep(0.08)
        history = call("studio_playlist_history")
    if (
        after["next_start"] is not None
        or not values
        or None in values
        or history["count"] != start["count"] + 1
        or start["last"]
        or history["last"]
        or history["generation"] <= start["generation"]
        or after["fx_enabled"] != before["fx_enabled"]
        or before["items"][slot]["plugin"] is not None
        or after["items"][slot]["plugin"] != "Fruity Balance"
        or any(
            a != b
            for i, (a, b) in enumerate(zip(before["items"], after["items"]))
            if i != slot
        )
    ):
        return
    receipt = {
        "id": secrets.token_urlsafe(24),
        "project": token,
        "mixer": mixer,
        "slot": slot,
        "before": before,
        "after": after,
        "history": history,
        "values": values,
    }
    target = _receipt_file()
    with tempfile.NamedTemporaryFile(mode="w", dir=target.parent, delete=False) as out:
        json.dump(receipt, out)
    os.replace(out.name, target)
    result["undo_receipt"] = receipt["id"]


def fl_rollback_mixer_effect(project_token: str, undo_receipt: str) -> dict:
    """Undo one verified Fruity Balance slot insertion in the same project. Requires the latest matching receipt, unchanged effect values, mixer chain and undo history. Does not save."""
    target = _receipt_file()
    try:
        record = json.loads(target.read_text())
    except FileNotFoundError:
        raise ValueError("No unused mixer effect receipt") from None
    if (record["id"], record["project"]) != (undo_receipt, project_token):
        raise ValueError("No matching effect receipt for this project")
    mixer, slot = record["mixer"], record["slot"]
    expected = record["history"]
    if (
        _chain(mixer, project_token) != record["after"]
        or call("studio_playlist_history") != expected
        or _values(mixer, slot) != record["values"]
    ):
        raise ValueError("The mixer effect or undo history changed")
    call("studio_mixer_slot_target", {"track": mixer, "focus": True})
    target.unlink()
    call(
        "studio_mixer_effect_undo",
        {
            "track": mixer,
            "slot": slot,
            "expected": expected,
            "values": record["values"],
            "mix": record["after"]["items"][slot]["mix"],
            "confirmed_token": project_token,
        },
    )
    time.sleep(0.25)
    restored = _chain(mixer, project_token)
    state = call("studio_playlist_history")
    return {
        "verified": restored == record["before"]
        and state["count"] == expected["count"]
        and state["last"] == 1,
        "mixer": mixer,
        "slot": slot,
        "chain": restored,
    }


def register(mcp):
    mcp.tool(fl_insert_mixer_effect)
    mcp.tool(fl_rollback_mixer_effect)
