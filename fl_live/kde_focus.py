"""Opt-in, temporary focus protection for FL on the local KWin 6.8 desktop."""

import contextlib
import fcntl
import os
import re
import select
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path


def _insert(data, key):
    # Preserve comments, escaping, unrelated sections and the existing rule order.
    if "Description=FL Live transient focus guard" in data:
        raise RuntimeError(
            "An FL Live focus rule already exists. Inspect KWin Window Rules."
        )
    if data and not data.endswith("\n"):
        raise ValueError("Unexpected KWin rule file format")
    if not data:
        data = "[General]\n"
    section = list(re.finditer(r"(?m)^\[General\]\n", data))
    if len(section) != 1:
        raise ValueError("Expected one KWin General section")
    offset = section[0].end()
    tail = data[offset:].split("[", 1)[0]
    order = re.findall(r"(?m)^Order=(.*)$", tail)
    if len(order) > 1 or re.search(r"(?m)^rules=.+$", tail):
        raise ValueError("Unsupported KWin rule order")
    if order:
        if not re.fullmatch(r"[a-zA-Z0-9_,-]*", order[0]):
            raise ValueError("Unexpected KWin order encoding")
        offset += tail.index("Order=") + len("Order=")
        data = data[:offset] + key + ("," if order[0] else "") + data[offset:]
    else:
        data = data[:offset] + "Order=" + key + "\n" + data[offset:]
    return data + (
        f"\n[{key}]\nDescription=FL Live transient focus guard\n"
        "wmclass=fl64.exe\nwmclassmatch=1\nacceptfocus=false\nacceptfocusrule=2\n"
    )


def _remove(current, key):
    # KWin or its settings panel may have rewritten the file during the job.
    current = re.sub(rf"(?ms)^\[{re.escape(key)}\]\n.*?(?=^\[|\Z)", "", current)

    def clean(m):
        return "Order=" + ",".join(k for k in m[1].split(",") if k != key)

    return re.sub(r"(?m)^Order=(.*)$", clean, current)


def _read(path):
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise RuntimeError("Refusing non-regular KWin configuration")
    return path.read_bytes().decode() if path.exists() else None


def _replace(path, old, new):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        if new is not None:
            out.write(new.encode())
    try:
        if _read(path) != old:
            raise RuntimeError("KWin rules changed concurrently")
        if new is None:
            path.unlink()
        else:
            if old is not None:
                tmp.chmod(path.stat().st_mode & 0o777)
            tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _kwin(method):
    return subprocess.check_output(
        ["qdbus6", "org.kde.KWin", "/KWin", "org.kde.KWin." + method],
        text=True,
        timeout=4,
    )


def _reload():
    _kwin("reconfigure")
    time.sleep(0.5)


@contextlib.contextmanager
def _rule(path):
    key = str(uuid.uuid4())
    original = _read(path)
    installed = _insert(original or "", key)
    _replace(path, original, installed)
    try:
        _reload()
        yield
    finally:
        current = _read(path)
        if current == installed:
            _replace(path, current, original)
        elif current and key in current:
            _replace(path, current, _remove(current, key))
        _reload()


def _check_desktop():
    if os.environ.get("XDG_SESSION_TYPE") != "wayland" or not re.search(
        r"(?m)^KWin version: 6\.8\.", _kwin("supportInformation")
    ):
        raise RuntimeError(
            "Focus protection requires the tested KWin 6.8 Wayland desktop"
        )

    def prop(*args):
        return subprocess.check_output(["xprop", *args], timeout=2, text=True)

    active = prop("-root", "_NET_ACTIVE_WINDOW").split()[-1]
    if not re.fullmatch(r"0x[0-9a-fA-F]+", active) or int(active, 16) == 0:
        raise RuntimeError("No foreground window found")
    if "fl64.exe" in prop("-id", active, "WM_CLASS").casefold():
        raise RuntimeError(
            "Bring another application to the foreground before protecting focus"
        )


def _script(method, *args, endpoint="/Scripting"):
    return subprocess.check_output(
        ["qdbus6", "org.kde.KWin", endpoint, "org.kde.kwin." + method, *args],
        text=True,
        timeout=3,
    ).strip()


@contextlib.contextmanager
def _background(path):
    name = "fl-live-" + uuid.uuid4().hex
    script = Path(__file__).with_name("kde_dialogs.js")
    loaded = False
    try:
        with _rule(path):
            handle = _script("Scripting.loadScript", str(script.resolve()), name)
            if not handle.isdigit():
                raise RuntimeError("Unable to load FL Live's KWin export script")
            loaded = True
            _script("Script.run", endpoint=f"/Scripting/Script{handle}")
            time.sleep(0.15)
            if _script("Scripting.isScriptLoaded", name) != "true":
                raise RuntimeError("KWin rejected FL Live's export script")
            yield
    finally:
        if loaded:
            _script("Scripting.unloadScript", name)


def _watch():
    # Keep cleanup independent of the stdio process, including client cancellation.
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    with (runtime / "fl-live-focus.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _check_desktop()
        with _background(config / "kwinrulesrc"):
            print("ready", flush=True)
            sys.stdin.buffer.read(1)


@contextlib.contextmanager
def protect(enabled):
    if not enabled:
        yield
        return
    with subprocess.Popen(
        [sys.executable, "-m", "fl_live.kde_focus"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    ) as worker:
        try:
            if (
                not select.select([worker.stdout], [], [], 12)[0]
                or worker.stdout.readline() != b"ready\n"
            ):
                raise RuntimeError("KDE focus guard did not start")
            yield
        finally:
            worker.stdin.close()
            if worker.wait(timeout=15):
                error = worker.stderr.read().decode(errors="replace").strip()
                raise RuntimeError(
                    f"KDE focus guard stopped. {error} Check KWin Window Rules before retrying."
                )


if __name__ == "__main__":
    try:
        _watch()
    except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
