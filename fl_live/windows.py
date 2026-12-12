"""FL Studio's Wine windows, addressed through a narrowly scoped Win32 helper."""

import contextlib
import contextvars
import csv
import os
import re
import shutil
import struct
import subprocess
import tempfile
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from io import BytesIO, StringIO
from pathlib import Path
from statistics import median

from PIL import Image

from .bridge import call
from .kde_focus import protect
from .paths import wine_prefix as _wine_prefix

NATIVE_HELPER = Path(__file__).resolve().parents[1] / "native" / "fl-window.exe"
KEYS = {"return": 13, "escape": 27, "up": 38, "right": 39, "left": 37, "down": 40}


def _native(
    *args: object, helper_default=NATIVE_HELPER, helper_env="FL_LIVE_WINDOW_HELPER"
) -> bytes:
    helper = Path(os.environ.get(helper_env, helper_default)).expanduser().resolve()
    if not helper.is_file():
        raise RuntimeError(
            f"Win32 helper missing at {helper}. Build it with make -C native."
        )
    prefix = _wine_prefix()
    if not (prefix / "system.reg").is_file():
        raise RuntimeError(f"Wine prefix does not exist: {prefix}")
    env = dict(os.environ, WINEPREFIX=str(prefix), WINEDEBUG="-all")
    command = [os.environ.get("FL_LIVE_WINE", "wine"), str(helper), *map(str, args)]
    try:
        result = subprocess.run(
            command, env=env, capture_output=True, timeout=6, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"FL window helper did not answer: {exc}") from exc
    if result.returncode:
        error = result.stderr.decode(errors="replace").strip()
        raise RuntimeError(f"FL window operation {args[0]} stopped. {error}")
    return result.stdout


_bound = contextvars.ContextVar("fl_window_session", default=None)


@contextlib.contextmanager
def bind_window():
    """Match the MIDI process to Wine before the first edit and pin its HWND."""
    state = call("studio_session", {})
    prefix = _wine_prefix()
    if state.get("drive_c_inode") != (prefix / "drive_c").stat().st_ino:
        raise RuntimeError(
            "The MIDI controller and window helper use different Wine prefixes, or the controller needs reloading."
        )
    if state.get("prefix") and Path(state["prefix"]).resolve() != prefix:
        raise RuntimeError("The active FL process reports a different Wine prefix.")
    session = _WindowSession.connect()
    if str(state.get("windows_pid")) != session.pid:
        raise RuntimeError(
            "The FL MIDI device and window belong to different processes."
        )
    token = _bound.set(session)
    try:
        yield
    finally:
        _bound.reset(token)


@dataclass(frozen=True)
class _WindowSession:
    hwnd: str
    pid: str
    title: str

    @classmethod
    def connect(cls):
        if _bound.get() is not None:
            return _bound.get()
        hwnd, pid, title = _native("session").decode().split("\t", 2)
        return cls(hwnd, pid, title)

    def run(self, action, *arguments):
        return _native(action, self.hwnd, self.pid, *arguments)

    def capture(self, action, *arguments):
        with Image.open(BytesIO(self.run(action, *arguments))) as image:
            return image.convert("RGB")

    def point(self, action, image, x, y, *arguments):
        self.run(action, *arguments, image.width, image.height, x, y)

    def capture_popup(self, popup_count=1, index=0):
        return self.capture("capture-popup", index, popup_count)

    def popup_key(self, key, popup_count=1, repeat=1):
        self.run("popup-key", popup_count, KEYS[key], repeat)

    def count_popups(self):
        return int(self.run("popup-count"))


@dataclass(frozen=True)
class _Word:
    text: str
    left: int
    top: int
    width: int
    height: int
    confidence: float

    @property
    def right(self):
        return self.left + self.width

    @property
    def center_y(self):
        return self.top + self.height // 2


def _english_data():
    configured = os.environ.get("TESSDATA_PREFIX")
    if configured:
        return Path(configured).expanduser()
    local = Path.home() / ".local/share/tessdata"
    return local if (local / "eng.traineddata").is_file() else None


def _ocr(image: Image.Image, page_mode: int = 6) -> list[list[_Word]]:
    tesseract = shutil.which("tesseract")
    if not tesseract:
        raise RuntimeError(
            "FL menu labels require the tesseract command and English language data."
        )
    data = _english_data()
    command = [
        tesseract,
        "stdin",
        "stdout",
        "-l",
        "eng",
        "--psm",
        str(page_mode),
        "-c",
        "tessedit_create_tsv=1",
    ]
    if data is not None:
        command.extend(("--tessdata-dir", str(data)))
    png = BytesIO()
    image.save(png, "PNG")
    try:
        result = subprocess.run(
            command, input=png.getvalue(), capture_output=True, timeout=6, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"Could not read the FL window labels: {exc}") from exc
    if result.returncode:
        error = result.stderr.decode(errors="replace").strip()
        raise RuntimeError(
            f"Could not read FL window labels. Check Tesseract English data. {error}"
        )
    lines = defaultdict(list)
    for row in csv.DictReader(StringIO(result.stdout.decode()), delimiter="\t"):
        if row["level"] != "5" or not row["text"]:
            continue
        key = (row["block_num"], row["par_num"], row["line_num"])
        lines[key].append(
            _Word(
                row["text"],
                int(row["left"]),
                int(row["top"]),
                int(row["width"]),
                int(row["height"]),
                float(row["conf"]),
            )
        )
    return list(lines.values())


def _words(value: str) -> list[str]:
    return re.findall(r"[^\W_]+", value.casefold())


def _menu_label(line: list[_Word]) -> str:
    """Leave the shortcut column off a popup menu row."""
    label = []
    font_height = median(word.height for word in line)
    previous = None
    for word in line:
        if previous is not None and word.left - previous.right > font_height * 1.7:
            break
        label.append(word.text)
        previous = word
    return " ".join(label)


def _selected_row(image: Image.Image, line: list[_Word]) -> bool:
    # The supported menu style paints the highlight across the entire row.
    x = max(4, image.width // 55)
    y = int(median(word.center_y for word in line))
    normal = Counter(
        image.getpixel((x, row)) for row in range(3, image.height - 3)
    ).most_common(1)[0][0]
    sample = image.getpixel((x, y))
    return sum(normal) - sum(sample) >= 174 and all(
        image.getpixel((x, y + delta)) == sample for delta in (-2, -1, 1, 2)
    )


def _popup_target(session, label, popup_count, index):
    image = session.capture_popup(popup_count, index)
    lines = _ocr(image)
    matches = [line for line in lines if _words(_menu_label(line)) == _words(label)]
    if len(matches) != 1:
        raise RuntimeError(f"Could not verify the FL menu item {label!r}.")
    return image, lines, matches[0]


def _require_popup_item(session, label, popup_count=1, index=0):
    image, _, target = _popup_target(session, label, popup_count, index)
    if not _selected_row(image, target):
        raise RuntimeError(f"Could not verify the highlighted FL menu item {label!r}.")


def _navigate_popup_item(session, label, popup_count=1):
    # The physical pointer can highlight a row as the menu opens. Read the actual selection.
    for _ in range(24):
        image, lines, target = _popup_target(session, label, popup_count, 0)
        if _selected_row(image, target):
            return
        highlighted = [line for line in lines if _selected_row(image, line)]
        if len(highlighted) > 1:
            raise RuntimeError("More than one FL menu row appears highlighted.")
        key = "up" if highlighted and highlighted[0][0].top > target[0].top else "down"
        session.popup_key(key, popup_count)
    raise RuntimeError(f"Could not highlight the FL menu item {label!r}.")


def _kde_screen_locked():
    if "KDE" not in os.environ.get("XDG_CURRENT_DESKTOP", "").upper().split(":"):
        return False
    try:
        result = subprocess.run(
            ["gdbus", "call", "--session", "--dest", "org.freedesktop.ScreenSaver",
             "--object-path", "/ScreenSaver", "--method", "org.freedesktop.ScreenSaver.GetActive"],
            capture_output=True, timeout=1, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and result.stdout.strip() == b"(true,)"


def _open_menu(session, label):
    _wait_for(lambda: session.count_popups() == 0, 4, "FL to close its previous menu")
    image = session.capture("capture-menubar")
    if image.getbbox() is None and _kde_screen_locked():
        raise RuntimeError("The FL menu image is blank and the KDE desktop is locked. Unlock it before retrying.")
    words = [
        word
        for line in _ocr(image, 7)
        for word in line
        if _words(word.text) == _words(label) and word.confidence >= 75
    ]
    if len(words) != 1:
        raise RuntimeError(f"Could not verify the {label!r} label on FL's menu bar.")
    word = words[0]
    session.point("menubar-click", image, word.left + word.width // 2, word.center_y)
    _wait_for(lambda: session.count_popups() == 1, 4, f"the {label} menu")


def capture_popup(popup_count: int = 1, index: int = 0) -> Image.Image:
    """Read an FL-owned popup's client area. Index 0 is the frontmost popup."""
    return _WindowSession.connect().capture_popup(popup_count, index)


def require_popup_item(label: str, popup_count: int = 1, index: int = 0) -> None:
    """Require matching text and visible selection before committing a popup action."""
    _require_popup_item(_WindowSession.connect(), label, popup_count, index)


def popup_labels(popup_count: int = 1, index: int = 0) -> list[str]:
    return [_menu_label(line) for line in _ocr(capture_popup(popup_count, index))]


def popup_count() -> int:
    return _WindowSession.connect().count_popups()


def popup_key(key: str, popup_count: int = 1, repeat: int = 1) -> None:
    _WindowSession.connect().popup_key(key, popup_count, repeat)


def confirm_popup(popup_count: int = 1) -> None:
    """Post Return to the frontmost verified FL-owned popup."""
    popup_key("return", popup_count)


def open_tools() -> None:
    """Open the verified Tools menu from an otherwise idle FL menu bar."""
    _open_menu(_WindowSession.connect(), "Tools")


def _wait_for(predicate, seconds, description, interval=0.12):
    deadline = time.monotonic() + seconds
    while True:
        if predicate():
            return
        if time.monotonic() >= deadline:
            raise RuntimeError(
                f"Timed out waiting for {description}. Inspect FL before retrying."
            )
        time.sleep(interval)


def _output_path(value: str, suffix: str) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute() or path.suffix.casefold() != suffix:
        raise ValueError(f"Provide an absolute {suffix} output path.")
    path = path.parent.resolve(strict=True) / path.name
    if not path.parent.is_dir():
        raise ValueError(f"Output parent must be an existing directory: {path.parent}")
    if path.exists() or path.is_symlink():
        raise FileExistsError(f"Output already exists: {path}")
    _wine_path(path)
    return path


def _wine_path(path: Path) -> str:
    drive = _wine_prefix() / "dosdevices/z:"
    if not drive.exists() or not drive.samefile("/"):
        raise RuntimeError(
            "The selected Wine prefix needs its Z: drive mapped to the Unix root."
        )
    invalid = r'[<>:"/\\|?*\x00-\x1f]'
    if any(
        re.search(invalid, part) or part.endswith((".", " ")) for part in path.parts[1:]
    ):
        raise ValueError(f"Invalid Windows file path: {path}")
    return "Z:" + str(path).replace("/", "\\")


def _require_idle_project():
    state = call("live_state", {})
    if state["project_loading"] or not state["safe_to_edit"]:
        raise RuntimeError(
            "Wait for FL Studio to finish loading or editing the project."
        )
    if state["playing"] or state["recording"]:
        raise RuntimeError(
            "Stop FL Studio playback and disarm recording before saving or rendering."
        )
    return state


def _open_save_dialog(session, export_wave):
    _require_idle_project()
    _wait_for(lambda: session.run("studio-ready") == b"1", 4, "FL's main window")
    _open_menu(session, "File")
    try:
        session.popup_key("down", repeat=10 if export_wave else 5)
        _navigate_popup_item(session, "Export" if export_wave else "Save as")
        if export_wave:
            session.popup_key("right")
            _wait_for(lambda: session.count_popups() == 2, 4, "the Export submenu")
            _navigate_popup_item(session, "Wave file", popup_count=2)
        # MIDI still answers in the menu. Recheck the pinned project before
        # opening a modal file dialog, which may block further MIDI calls.
        call("studio_session", {})
        session.popup_key("return", popup_count=2 if export_wave else 1)
    except RuntimeError:
        count = session.count_popups()
        for old_count in range(count, 0, -1):
            if session.count_popups() == old_count:
                session.popup_key("escape", old_count)
                time.sleep(0.11)
        raise
    _wait_for(lambda: session.run("wait-save") == b"1", 6, "FL's Save dialog")


def _submit_file(session, path, extension):
    if path.exists() or path.is_symlink():
        raise FileExistsError(f"Output already exists: {path}")
    session.run("submit-save", _wine_path(path), extension)


def _is_flp(path):
    try:
        with path.open("rb") as file:
            header = file.read(22)
            return (
                len(header) == 22
                and header[:8] == b"FLhd\x06\x00\x00\x00"
                and header[14:18] == b"FLdt"
                and os.fstat(file.fileno()).st_size
                >= 22 + struct.unpack_from("<I", header, 18)[0]
            )
    except FileNotFoundError:
        return False


def fl_save_as(path: str, preserve_kde_focus: bool = False) -> dict:
    """Save the open FL Studio project to a new absolute .flp path, then verify the file. On KDE 6.8, preserve_kde_focus temporarily blocks focus for all FL windows through KWin Window Rules and hides new FL menus and export dialogs. Use only with FL in the background."""
    target = _output_path(path, ".flp")
    _require_idle_project()
    session = _WindowSession.connect()
    with protect(preserve_kde_focus):
        _open_save_dialog(session, export_wave=False)
        _submit_file(session, target, "flp")
        _wait_for(
            lambda: session.run("studio-ready") == b"1" and _is_flp(target),
            30,
            "FL to write the project",
        )
    return {"path": str(target), "bytes": target.stat().st_size}


def _find_phrase(lines, label):
    wanted = _words(label)
    matches = []
    for line in lines:
        words = [
            (word, normalized) for word in line if (normalized := _words(word.text))
        ]
        for start in range(len(words)):
            tokens = []
            for index in range(start, len(words)):
                tokens.extend(words[index][1])
                if tokens == wanted:
                    matches.append([word for word, _ in words[start : index + 1]])
                    break
                if tokens != wanted[: len(tokens)]:
                    break
    return matches


def _checkbox(image, words):
    """Locate the circular indicator directly beside an OCR-verified label."""
    left = words[0].left
    y = int(median(word.center_y for word in words))
    height = max(8, int(median(word.height for word in words)))
    background = Counter(
        image.getpixel((x, y)) for x in range(3, image.width - 3)
    ).most_common(1)[0][0]

    def contrast(x, y):
        rgb = image.getpixel((x, y))
        return sum(abs(a - b) for a, b in zip(rgb, background))

    search = range(max(2, left - 3 * height), min(image.width - 2, left + 2 * height))
    runs = []
    start = None
    for x in search:
        if max(contrast(x, y + delta) for delta in (-3, 0, 3)) >= 24:
            if start is None:
                start = x
        elif start is not None:
            runs.append((start, x - 1))
            start = None
    indicators = []
    for start, end in runs:
        width = end - start + 1
        center = (start + end) // 2
        if not (height * 0.9 <= width <= height * 2.2 and left - center < 2.5 * height):
            continue
        radius = max(2, width // 3)
        if min(contrast(center, y + delta) for delta in (-radius, radius)) >= 55:
            indicators.append((center, width))
    if len(indicators) != 1:
        raise RuntimeError(
            "Could not locate the FL checkbox beside the verified label."
        )
    x, width = indicators[0]
    margin = max(1, width // 8)
    fill = [
        image.getpixel((col, row))
        for col in range(x - margin, x + margin + 1)
        for row in range(y - margin, y + margin + 1)
    ]
    red = median(rgb[0] for rgb in fill)
    warmth = median(rgb[0] - rgb[2] for rgb in fill)
    if red >= 215 and warmth >= 60:
        return True, x, y
    if red < 190 and warmth < 65:
        return False, x, y
    raise RuntimeError("Could not determine whether the FL checkbox is checked.")


def _read_checkbox(image, label, page_mode=6):
    phrases = _find_phrase(_ocr(image, page_mode), label)
    if len(phrases) != 1:
        raise RuntimeError(
            f"Could not verify the {label!r} checkbox on the render form."
        )
    return _checkbox(image, phrases[0])


def _panel(session, name, panel):
    return session.capture("capture-render-panel", name, panel)


def _set_split(session, name, split):
    panel = "Miscellaneous"
    label = "Split mixer tracks"
    image = _panel(session, name, panel)
    initial, x, y = _read_checkbox(image, label)
    if initial == split:
        return
    session.point("render-panel-click", image, x, y, name, panel)
    time.sleep(0.25)
    _wait_for(
        lambda: _read_checkbox(_panel(session, name, panel), label)[0] == split,
        4,
        "FL to apply the split-mixer render setting",
    )


def _mode(session, name):
    panel = _panel(session, name, "Project type")
    lines = _ocr(panel)
    for label in ("Full song", "Pattern", "Song selection"):
        phrases = _find_phrase(lines, "Mode " + label)
        if len(phrases) == 1:
            return label, panel, phrases[0][1]
    raise RuntimeError("Could not verify the FL render mode.")


def _set_full_song(session, name):
    label, image, word = _mode(session, name)
    if label == "Full song":
        return
    session.point(
        "render-panel-click",
        image,
        word.left + word.width // 2,
        word.center_y,
        name,
        "Project type",
    )
    _wait_for(lambda: session.count_popups() == 1, 4, "the render mode menu")
    popup = session.capture("capture-render-popup", name)
    if len(_find_phrase(_ocr(popup), "Full song")) != 1:
        raise RuntimeError(
            "Could not verify the Full song option in the render mode menu."
        )
    # Full song is the first option. FL drops Song selection when no range is selected.
    for _ in range(2 if label == "Pattern" and popup.height >= word.height * 6 else 1):
        session.run("render-popup-key", name, KEYS["up"])
    session.run("render-popup-key", name, KEYS["return"])
    _wait_for(lambda: session.count_popups() == 0, 4, "the render mode menu to close")
    if _mode(session, name)[0] != "Full song":
        raise RuntimeError("FL did not switch the render mode to Full song.")


def _render_settings(session, name, split):
    _set_full_song(session, name)
    _set_split(session, name, split)
    upload = _panel(session, name, "Upload to 3rd party service")
    if _read_checkbox(upload, "Upload to 3rd party service")[0]:
        raise RuntimeError("FL's upload option is enabled. No render was started.")
    form = session.capture("capture-render", name)
    bottom = form.crop(
        (0, int(form.height * 0.92), int(form.width * 0.48), form.height)
    )
    if _read_checkbox(bottom, "Show file(s) when complete", 7)[0]:
        raise RuntimeError("FL's show-files option is enabled. No render was started.")


def _wave_info(path):
    """Validate complete little-endian PCM/float WAVE exports, including extensible WAV."""
    length = path.stat().st_size
    audio_format = None
    data_length = None
    with path.open("rb") as file:
        header = file.read(12)
        if len(header) != 12 or header[:4] != b"RIFF" or header[8:12] != b"WAVE":
            raise ValueError(f"Not a supported RIFF WAVE file: {path.name}")
        declared_length = struct.unpack_from("<I", header, 4)[0] + 8
        if declared_length != length:
            raise ValueError(f"Incomplete WAVE file: {path.name}")
        while file.tell() + 8 <= length:
            chunk, size = struct.unpack("<4sI", file.read(8))
            end = file.tell() + size + size % 2
            if end > length:
                raise ValueError(f"Incomplete WAVE chunk: {path.name}")
            if chunk == b"fmt " and size >= 16:
                audio_format = struct.unpack("<HHIIHH", file.read(16))
            if chunk == b"data":
                data_length = size
            if audio_format is not None and data_length is not None:
                break
            file.seek(end)
    if audio_format is None or not data_length:
        raise ValueError(f"Missing audio in WAVE file: {path.name}")
    encoding, channels, rate, _bytes_per_second, alignment, bits = audio_format
    if (
        encoding not in (1, 3, 0xFFFE)
        or min(rate, channels, alignment, bits) <= 0
        or data_length % alignment
    ):
        raise ValueError(f"Unsupported WAVE sample format: {path.name}")
    return {
        "bytes": length,
        "sample_rate": rate,
        "channels": channels,
        "bits": bits,
        "duration_seconds": data_length / alignment / rate,
    }


def _render_to_staging(session, stage_file, split, timeout):
    _open_save_dialog(session, export_wave=True)
    _submit_file(session, stage_file, "wav")
    _wait_for(
        lambda: session.run("wait-render", stage_file.name) == b"1",
        6,
        "FL's matching render dialog",
    )
    try:
        _render_settings(session, stage_file.name, split)
    except RuntimeError:
        if session.count_popups() == 0:
            session.run("cancel-render", stage_file.name)
        raise
    session.run("start-render", stage_file.name)
    _wait_for(
        lambda: session.run("studio-ready") == b"1",
        timeout,
        "FL to finish rendering",
        0.6,
    )
    if split:
        stem_prefix = stage_file.stem + "_"
        outputs = sorted(
            candidate
            for candidate in stage_file.parent.iterdir()
            if candidate.name.startswith(stem_prefix)
            and candidate.suffix.lower() == ".wav"
        )
        if not outputs:
            raise RuntimeError("FL returned without creating any split mixer WAVs.")
        return outputs
    if not stage_file.is_file():
        raise RuntimeError("FL returned without creating the requested WAV mix.")
    return [stage_file]


def fl_render_wav(
    path: str, split_tracks: bool = False, timeout_seconds: int = 180,
    preserve_kde_focus: bool = False,
) -> dict:
    """Render the open FL Studio arrangement to WAV and optionally export its mixer stems. On KDE 6.8, preserve_kde_focus temporarily blocks focus for all FL windows through KWin Window Rules and hides new FL menus and export dialogs. Use only with FL in the background."""
    if not 10 <= timeout_seconds <= 900:
        raise ValueError("timeout_seconds must be between 10 and 900 per render pass.")
    target = _output_path(path, ".wav")
    if split_tracks and any(
        item.name.casefold().startswith(target.stem.casefold() + "_")
        and item.suffix.lower() == ".wav"
        for item in target.parent.iterdir()
    ):
        raise FileExistsError("One or more WAV files already use this stem prefix.")
    initial_mode = _require_idle_project()["mode"]
    session = _WindowSession.connect()
    stage = Path(tempfile.mkdtemp(prefix=".fl-render-", dir=target.parent))
    stage_file = stage / target.name
    try:
        with protect(preserve_kde_focus):
            mix = _render_to_staging(session, stage_file, False, timeout_seconds)[0]
            if split_tracks:
                # Keep the mix path free for FL's second Save dialog, which would otherwise prompt.
                mix = stage / ".mix.wav"
                stage_file.rename(mix)
                stems = _render_to_staging(session, stage_file, True, timeout_seconds)
            else:
                stems = []
        outputs = [
            (mix, target, _wave_info(mix)),
            *((stem, target.parent / stem.name, _wave_info(stem)) for stem in stems),
        ]
        published = []
        try:
            for source, destination, _ in outputs:
                destination.hardlink_to(source)
                published.append((source, destination))
        except OSError:
            for source, destination in published:
                if destination.exists() and destination.samefile(source):
                    destination.unlink()
            raise
    except (OSError, RuntimeError, ValueError) as exc:
        raise RuntimeError(
            f"FL render stopped. Any partial output is in {stage}. {exc}"
        ) from exc
    shutil.rmtree(stage)
    records = [{"path": str(destination), **info} for _, destination, info in outputs]
    result = {"mix": records[0], "stems": records[1:]}
    if initial_mode == "pattern":
        try:
            if _require_idle_project()["mode"] != initial_mode:
                call("live_transport", {"action": "mode", "value": initial_mode})
                _wait_for(
                    lambda: call("live_state", {})["mode"] == initial_mode,
                    3,
                    "FL to confirm the original transport mode",
                )
        except RuntimeError as exc:
            result["transport_warning"] = str(exc)
    return result


def register(mcp):
    mcp.tool(fl_save_as)
    mcp.tool(fl_render_wav)
