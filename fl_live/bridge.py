"""Loopback client for the FL Live MIDI service."""

import contextlib
import contextvars
import fcntl
import json
import os
import socket
import time
from pathlib import Path

_token = contextvars.ContextVar("fl_project_token", default=None)


def port():
    return int(os.environ.get("FLSTUDIO_MCP_TCP_PORT", "9787"))


def rpc(request, timeout=3.0):
    data = json.dumps(request, allow_nan=False).encode() + b"\n"
    try:
        deadline = time.monotonic() + timeout
        with socket.create_connection(("127.0.0.1", port()), timeout=timeout) as sock:
            sock.sendall(data)
            buf = bytearray()
            while b"\n" not in buf:
                sock.settimeout(max(0.001, deadline - time.monotonic()))
                chunk = sock.recv(4096)
                if not chunk or len(buf) > 65536:
                    raise RuntimeError("Missing or oversized bridge reply")
                buf.extend(chunk)
            return json.loads(buf.split(b"\n", 1)[0])
    except (OSError, ValueError, RuntimeError) as exc:
        raise RuntimeError(
            f"Local FL bridge on {port()}: {exc}. Check fl_status. "
            "A write may have applied. Inspect before retrying."
        ) from exc


def _send(command, params, timeout):
    if len(json.dumps(dict(cmd=command, params=params), allow_nan=False)) > 1030:
        raise ValueError("MIDI request too large. Split it into smaller operations.")
    reply = rpc(
        dict(op="call", cmd=command, params=params, timeout=timeout), timeout + 2
    )
    if not reply.get("ok"):
        raise RuntimeError(
            f"{command}: {reply.get('error', 'bridge error')}. "
            "Inspect before retrying any write."
        )
    result = reply["data"]
    if isinstance(result, dict) and result.get("ok") is False:
        raise RuntimeError(f"{command}: {result}")
    return result


def call(command: str, params: dict | None = None, timeout: float = 6.0):
    """Pin all MIDI calls in this tool invocation to the first observed project."""
    params = dict(params or {})
    pin = _token.get()
    if pin is not None:
        if not pin:
            pin.append(_send("get_project_state", {}, 3)["project_token"])
        if params.get("_project_token", pin[0]) != pin[0]:
            raise RuntimeError("Project changed. Inspect the new session.")
        params["_project_token"] = pin[0]
    return _send(command, params, timeout)


@contextlib.contextmanager
def operation():
    directory = (
        Path(os.environ.get("XDG_RUNTIME_DIR", Path.home() / ".cache")) / "fl-live-mcp"
    )
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (directory / f"{port()}.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError(
                "Another FL Live job is running. Wait for it to finish."
            ) from exc
        tok = _token.set([])
        try:
            yield
        finally:
            _token.reset(tok)


def fl_status(check_window: bool = True) -> dict:
    """Check the MIDI connection and, by default, match the open Wine window to it. Ready describes MIDI. Window matching does not test menu visibility. Safe when FL is closed."""
    report = {"port": port(), "ready": False}
    try:
        health = rpc({"op": "health"})
        report["daemon"] = health
        if not health.get("alive"):
            report["next"] = (
                "Open FL and dismiss Welcome. Check MIDI pairing if already open. "
                "Preserve unsaved work before any restart."
            )
            return report
        report["fl"] = _send("ping", {}, 3)
        report["session"] = _send("studio_session", {}, 3)
        report["ready"] = not report["session"]["loading"]
        if check_window and report["ready"]:
            from .windows import bind_window, _kde_screen_locked, _WindowSession

            try:
                with operation(), bind_window():
                    if (
                        call("studio_session")["project_token"]
                        != report["session"]["project_token"]
                    ):
                        raise RuntimeError("Project changed during the status check")
                    window = _WindowSession.connect()
                    report["window"] = dict(matched=True, title=window.title.strip())
                    if _kde_screen_locked():
                        report["window"]["kde_desktop_locked"] = True
            except Exception as exc:
                report["window"] = dict(matched=False, reason=str(exc))
    except Exception as exc:
        report["error"] = str(exc)
        report["next"] = (
            "Check systemctl --user status fl-live-midi.service. If studio_session "
            "is unknown, install the extension and reload the controller."
        )
    return report
