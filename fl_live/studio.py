"""Whole operations against the open FL Studio editor."""

import hashlib
import re
import shutil
import tempfile
import io
import os
import subprocess
import time
from pathlib import Path
from typing import Literal

from PIL import ImageOps

from .bridge import call
from .paths import settings_directory


def _db():
    settings = settings_directory()
    return settings.parent / "Presets/Plugin database/Installed"


def fl_catalog(
    query: str = "", kind: Literal["Effects", "Generators"] | None = None
) -> dict:
    """Find exact Installed Browser preset paths on disk. Use one result with fl_insert_plugin."""
    root = _db()
    if not root.is_dir():
        raise ValueError(f"Missing FL Plugin database: {root}")
    items = sorted(
        str(p.relative_to(root))
        for p in root.glob("*/*/*.fst")
        if (not kind or p.parent.parent.name == kind)
        and query.casefold() in p.stem.casefold()
    )
    return {"total": len(items), "presets": items[:250], "truncated": len(items) > 250}


def _key(s):
    return "".join(c for c in s.casefold() if c.isalnum())


def _wait(read, accept, seconds=4):
    end = time.monotonic() + seconds
    while True:
        result = read()
        if accept(result):
            return result
        if time.monotonic() >= end:
            raise RuntimeError(
                f"FL did not reach the expected state. Inspect before retrying. Last read: {result}"
            )
        time.sleep(0.12)


def _browser(action, **p):
    return call("studio_browser", dict(action=action, **p), timeout=15)


def _walk(parts, anchor=None):
    _browser("focus", anchor=anchor)
    for _ in range(70):
        if _browser("top")["found"]:
            break
    else:
        raise RuntimeError("Could not reach the top of FL Browser")
    for pos, name in enumerate(parts):
        for _ in range(30):
            if _browser("find", name=name, expand=pos < len(parts) - 1)["found"]:
                break
        else:
            raise ValueError(
                f"Browser did not find {name!r}. Open the All tab and check the requested path."
            )


def _same_channel(actual, expected):
    return actual == expected or bool(
        re.fullmatch(re.escape(expected) + r" #\d+", actual)
    )


def _stage_audio(source):
    with source.open("rb") as f:
        header = f.read(12)
        if header[:4] not in (b"RIFF", b"RF64") or header[8:12] != b"WAVE":
            raise ValueError("Choose a WAV file")
        f.seek(0)
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    directory = _db().parents[2] / "Audio/Recorded/FL Live"
    directory.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"[^a-zA-Z0-9 _-]", "_", source.stem)[:32].strip() or "Audio"
    path = directory / (name + " " + digest[:12] + ".wav")
    if not path.exists():
        with tempfile.TemporaryDirectory(dir=directory) as tmp:
            staged = Path(tmp) / "media"
            shutil.copyfile(source, staged)
            with staged.open("rb") as f:
                if hashlib.file_digest(f, "sha256").hexdigest() != digest:
                    raise RuntimeError("Audio source changed while importing")
            path.hardlink_to(staged)
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != digest:
            raise RuntimeError(
                "An existing FL media file differs. Nothing overwritten."
            )
    return path


def fl_import_wav(path: str) -> dict:
    """Import a WAV into the open Playlist as an audio clip. Keeps a durable, content-named media copy in FL user Audio/Recorded/FL Live, even if insertion fails. FL chooses the placement. Verifies the new audio channel, not the playlist position."""
    from . import windows

    source = Path(path).expanduser().resolve(strict=True)
    if not source.is_file() or source.suffix.lower() != ".wav":
        raise ValueError("Expected a local WAV file")
    before = call("studio_rack", {})
    call("studio_prepare", {})
    media = _stage_audio(source)
    _walk(["Recorded", "FL Live", media.name])
    target = dict(name=media.name, audio=True)
    _browser("open", **target)
    _wait(lambda: call("studio_session", {}), lambda r: r["popup"])
    windows.popup_key("down", repeat=3)
    time.sleep(0.15)
    _require_selected("Send to playlist as an audio clip")
    _browser("check", **target)
    windows.confirm_popup()
    after = _wait(
        lambda: call("studio_rack", {}, timeout=20),
        lambda r: r["count"] != before["count"],
        seconds=15,
    )
    if (
        after["count"] != before["count"] + 1
        or after["type"] != 4
        or not _same_channel(after["last"], media.stem)
    ):
        raise RuntimeError(
            f"Rack changed but audio channel did not match. Inspect {after}"
        )
    return dict(
        channel=after["count"] - 1,
        name=after["last"],
        media=str(media),
        verified="audio channel",
        placement="chosen by FL",
    )


def fl_show_all_channels() -> dict:
    """Expose the whole Channel Rack when a filter hides instruments. May change the rack selection and leave the All group visible. Requires a docked English rack when filtered."""
    from . import windows

    state = call("studio_filter", {"focus": True})
    for _ in range(64):
        if state["visible"] == state["total"]:
            return dict(verified=True, channels=state["total"])
        if not state["focused"]:
            raise RuntimeError("The Channel Rack lost focus. Select its All group.")
        windows._WindowSession.connect().run("rack-previous-group")
        time.sleep(0.09)
        state = call("studio_filter", {})
    if state["visible"] == state["total"]:
        return dict(verified=True, channels=state["total"])
    raise RuntimeError("Could not expose the whole Channel Rack. Select its All group.")


def fl_insert_plugin(preset: str, mixer: int | None = None) -> dict:
    """Load one exact fl_catalog path in open FL. Generators get a new channel. Effects need a mixer index with an instrument already routed there and use the first empty slot. Changes FL selection and opens editors. Stop playback and leave FL menus alone during this operation."""
    from . import windows

    parts = preset.split("/")
    if (
        len(parts) != 3
        or parts[0] not in ("Effects", "Generators")
        or any(s in ("", ".", "..") for s in parts)
        or not preset.endswith(".fst")
        or not (_db() / preset).is_file()
    ):
        raise ValueError("Choose an exact Installed path from fl_catalog")
    # FL exposes captions but no full path for the selected Browser node.
    # An expanded sibling can contain another preset with the same caption.
    # Identical New/VST3 duplicates are common and harmless.
    candidates = [
        f for f in _db().rglob("*.fst") if f.name.casefold() == parts[-1].casefold()
    ]
    if len(candidates) > 1:
        hashes = set()
        for candidate in candidates:
            with candidate.open("rb") as f:
                hashes.add(hashlib.file_digest(f, "sha256").digest())
        if len(hashes) > 1:
            raise ValueError(
                "Different Installed presets share this caption. FL cannot verify which Browser node is selected."
            )
    effect = parts[0] == "Effects"
    if effect != (mixer is not None):
        raise ValueError("Specify mixer only for effects, where it is required")
    before = call("studio_rack", {"track": mixer})
    if effect:
        fl_show_all_channels()
    anchor = call("studio_prepare", {"track": mixer})["anchor"]
    if effect:
        time.sleep(0.65)
    _walk(["Plugin database", "Installed", *parts], anchor)
    target = dict(name=parts[-1], track=mixer, anchor=anchor, slots=before.get("slots"))
    _browser("open", **target)
    _wait(lambda: call("studio_session", {}), lambda r: r["popup"])
    for _ in range(1 if effect else 2):
        _browser("down", **target)
    time.sleep(0.12)
    _require_selected(
        "Send to selected channel or focused plugin"
        if effect
        else "Open in new channel"
    )
    _browser("check", **target)
    windows.confirm_popup()
    read = lambda: call("studio_rack", {"track": mixer}, timeout=35)
    # FL can publish a generic Fruity Wrapper channel while a VST is
    # constructing. Continue reads only, never replay the insertion.
    def identified(rack):
        if rack == before:
            return False
        if effect:
            name = rack["slots"][before["slots"].index(None)]
        else:
            name = rack["plugin"]
        return bool(name) and (_key(name) != "fruitywrapper" or _key(Path(preset).stem) == "fruitywrapper")

    after = _wait(read, identified, seconds=35)
    if effect:
        slot = before["slots"].index(None)
        altered = [i for i in range(10) if before["slots"][i] != after["slots"][i]]
        plugin = after["slots"][slot]
        valid = altered == [slot]
        result = dict(
            mixer=mixer,
            slot=slot,
            anchor_channel=anchor,
            chain_enabled=after["enabled"],
        )
    else:
        plugin = after["plugin"]
        valid = after["count"] == before["count"] + 1
        result = dict(channel=after["count"] - 1, name=after["last"])
    if not valid or _key(plugin or "") != _key(Path(preset).stem):
        raise RuntimeError(
            f"FL changed but plugin identity or destination differs. Inspect before retrying. {after}"
        )
    # The slot can appear while FL is still constructing the editor.
    # Wait for the next job to be safe without replaying the insertion.
    _wait(lambda: call("live_state", {}), lambda r: r["safe_to_edit"], seconds=15)
    return dict(verified=True, plugin=plugin, **result)


def fl_save_current(project_token: str) -> dict:
    """Overwrite the active project's current file using FL Save. Only on the user's explicit save request. Supply the token from fl_status. FL cannot report the destination path through MIDI. Use Save As for an unnamed project."""
    before = call("studio_session", {})
    if before["project_token"] != project_token:
        raise ValueError("Project changed since inspection")
    call("studio_save", {"confirmed_token": project_token}, timeout=20)

    def read_save():
        state = call("studio_session", {})
        if state.get("focused", "").casefold() in {
            "warning",
            "error",
            "save as",
            "save",
        }:
            raise RuntimeError(
                "FL opened a " + state["focused"] + " dialog. Save is unverified. "
                "Review the dialog in FL before continuing."
            )
        return state

    after = _wait(read_save, lambda s: not s["dirty"], seconds=8)
    return dict(
        requested=True,
        save_verified=False,
        was_dirty=before["dirty"],
        dirty_after=after["dirty"],
        disk_path_verified=False,
        detail="Save was requested. FL reports no pending changes. Check for a Save As dialog on an unnamed project. The saved path and file write cannot be verified via MIDI.",
    )


def _ocr_line(image):
    gray = ImageOps.autocontrast(image.convert("L"))
    if gray.getpixel((1, 1)) < 128:
        gray = ImageOps.invert(gray)
    gray = ImageOps.expand(gray.resize((gray.width * 4, gray.height * 4)), 20, 255)
    data = io.BytesIO()
    gray.save(data, format="PNG")
    env = os.environ.copy()
    local = Path.home() / ".local/share/tessdata"
    if (local / "eng.traineddata").exists():
        env.setdefault("TESSDATA_PREFIX", str(local))
    return (
        subprocess.check_output(
            ["tesseract", "stdin", "stdout", "--psm", "7"],
            input=data.getvalue(),
            timeout=5,
            env=env,
            stderr=subprocess.PIPE,
        )
        .decode()
        .strip()
    )


def _menu(key):
    call("studio_menu", {"key": key})
    time.sleep(0.09)


def _highlight(image):
    """Read only the dark highlighted row in FL's light English menu theme."""
    from collections import Counter

    gray = image.convert("L")
    x = 6
    column = [gray.getpixel((x, y)) for y in range(gray.height)]
    normal = Counter(column[3:-3]).most_common(1)[0][0]
    rows = []
    y = 2
    while y < gray.height - 2:
        top = y
        bg = column[y]
        while y < gray.height - 2 and column[y] == bg:
            y += 1
        if normal - bg < 60 or not 17 <= y - top <= 60:
            continue
        # The Tools menu has two columns. Follow the selection only to
        # its right edge, omitting the submenu arrow gutter.
        edge = x
        while edge < gray.width - 2 and gray.getpixel((edge, top + 2)) == bg:
            edge += 1
        if edge > 65:
            rows.append(_ocr_line(image.crop((18, top + 1, edge - 16, y - 1))))
    return rows[0] if len(rows) == 1 else ""


def _require_selected(label):
    from . import windows

    got = _highlight(windows.capture_popup())
    if _key(got) != _key(label):
        raise RuntimeError(
            f"Expected highlighted {label!r}, read {got!r}. No item confirmed."
        )


def _seek(label, count, limit):
    from . import windows

    session = windows._WindowSession.connect()
    got = ""
    for _ in range(limit):
        n = session.count_popups()
        if n != count:
            raise RuntimeError(
                f"Unexpected menu while locating {label!r}. No item confirmed."
            )
        got = _highlight(session.capture_popup(n, 0))
        if _key(got) == _key(label):
            return
        _menu("down")
    raise RuntimeError(
        f"Could not verify {label!r} in the open FL menu (last read {got!r}). No item confirmed."
    )


def fl_create_automation(
    index: int, slot: int, parameter: int, expected_caption: str | None = None
) -> dict:
    """Create one live linked automation clip for a plugin parameter at FL's current selection, with FL's default curve. Use slot -1 for global instrument index, else mixer index and slot 0–9. Briefly nudges then restores the parameter. Requires English menus. If the caption differs, inspect the reported title and supply its exact text. Do not interact with FL during the operation."""

    before = call("studio_rack", {})
    if call("studio_session", {})["popup"]:
        raise RuntimeError("Dismiss the existing menu first")
    if slot < 0:
        fl_show_all_channels()
    target = dict(index=index, slot=slot, parameter=parameter)
    _wait(lambda: call("live_state", {}), lambda r: r["safe_to_edit"])
    info = call("studio_tweak", dict(action="focus", **target))
    time.sleep(0.75)
    original = call(
        "studio_tweak", dict(action="tweak", expected_plugin=info["plugin"], **target)
    )["original"]
    time.sleep(0.15)
    current = call(
        "live_parameter",
        dict(expected_plugin=info["plugin"], expected_name=info["parameter"], **target),
    )["normalized"]
    if current is None or abs(original - current) > 0.00001:
        raise RuntimeError(
            "The plugin control did not return to its original value. Inspect it."
        )
    # FL abbreviates effect names in the header, e.g. Fruity Balance -> Balance.
    label = info["parameter"]
    expected = expected_caption or (
        info["target"] + " - " + label
        if slot < 0
        else info["plugin"].removeprefix("Fruity ")
        + " - "
        + info["target"]
        + " - "
        + label
    )
    allowed = {_key(expected)}
    if slot >= 0:
        allowed.add(
            _key(
                info["plugin"].removeprefix("Fruity ")
                + f" (Slot {slot + 1}) - "
                + info["target"]
                + " - "
                + label
            )
        )
    return _finish_clip(before, target, allowed, label)


def fl_time_selection(
    action: Literal["read", "set", "clear"] = "read",
    start: int | None = None,
    end: int | None = None,
) -> dict:
    """Read or set the open Playlist time selection in absolute ticks. Affects subsequent automation clip placement. End is exclusive. Read ppq for ticks per beat."""
    if action == "set" and (start is None or end is None or not 0 <= start < end):
        raise ValueError("Provide start and end ticks for a positive range")
    if action != "set" and (start is not None or end is not None):
        raise ValueError("Only set takes start and end")
    if action != "read":
        call("studio_range", dict(apply=True, start=start, end=end))
    got = call("studio_range", {})
    if action != "read":
        got["verified"] = (
            not got["active"]
            if action == "clear"
            else (got["active"] and (got["start"], got["end"]) == (start, end))
        )
    return got


def fl_automate_mixer(
    control: Literal["volume", "pan", "tempo"], index: int | None = None
) -> dict:
    """Create a linked automation clip for a mixer fader, pan or project tempo in the Playlist selection. Briefly nudges then restores the control. Use index only for mixer controls."""
    if (control == "tempo") != (index is None):
        raise ValueError("Tempo takes no index. Volume and pan need a mixer index.")
    before = call("studio_rack", {})
    target = dict(control=control, index=index)
    info = call("studio_mixer_tweak", target)
    time.sleep(0.2)
    if control == "tempo":
        current = call("live_state", {})["bpm"]
    else:
        row = call("live_get", dict(kind="mixer", index=index))
        current = row["volume"]["normalized"] if control == "volume" else row["pan"]
    if abs(current - info["value"]) > 0.00015:
        raise RuntimeError(
            "The original value did not read back after the nudge. Inspect it."
        )
    return _finish_clip(before, target, {_key(info["caption"])}, info["label"])


def _finish_clip(before, target, allowed, label):
    from . import windows

    time.sleep(0.35)
    _wait(windows.popup_count, lambda n: n == 0, seconds=4)
    windows.open_tools()
    time.sleep(0.25)
    if windows.popup_count() == 2:
        _menu("left")
    _seek("Last tweaked", 1, 23)
    _menu("right")
    time.sleep(0.28)
    image = windows.capture_popup(popup_count=2, index=0)
    caption = _ocr_line(image.crop((4, 3, image.width - 4, 21)))
    if _key(caption) not in allowed or not _key(caption).endswith(_key(label)):
        raise RuntimeError(
            f"Last tweaked header {caption!r} did not match {sorted(allowed)!r}. No item confirmed."
        )
    _seek("Create automation clip", 2, 9)
    if call("studio_rack", {}) != before:
        raise RuntimeError("Channel rack changed during menu navigation")
    windows.confirm_popup(popup_count=2)
    after = _wait(
        lambda: call("studio_rack", {}), lambda r: r["count"] != before["count"]
    )
    if (
        after["count"] != before["count"] + 1
        or after["type"] != 5
        or not _same_channel(after["last"], caption)
    ):
        raise RuntimeError(
            f"Rack changed but automation channel did not match. Inspect before retrying. {after}"
        )
    return dict(
        channel=after["count"] - 1,
        name=after["last"],
        verified="menu target and new automation channel",
        curve="FL default",
        **target,
    )


def register(mcp):
    mcp.tool(fl_catalog, annotations={"readOnlyHint": True})
    mcp.tool(fl_show_all_channels)
    mcp.tool(fl_insert_plugin)
    mcp.tool(fl_import_wav)
    mcp.tool(fl_create_automation)
    mcp.tool(fl_automate_mixer)
    mcp.tool(fl_time_selection)
    mcp.tool(fl_save_current, annotations={"destructiveHint": True})
