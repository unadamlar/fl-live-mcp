"""Own the ALSA ports for the FL controller and relay local FL Live requests."""

import base64
import binascii
import json
import os
import queue
import secrets
import socketserver
import threading
import time

import rtmidi

from .bridge import port

MAGIC = b"\x7dMCP"
VERSION = 2
REQUEST = 1
RESPONSE = 2
HEARTBEAT = 3
MAX_LINE = 8192
MIDI_NAME = "FLStudioMCP"


def _request_frame(request_id, command, params):
    body = json.dumps(
        {"v": VERSION, "cmd": command, "params": params},
        ensure_ascii=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return (
        b"\xf0"
        + MAGIC
        + bytes([REQUEST])
        + request_id
        + base64.b64encode(body.encode("ascii"))
        + b"\xf7"
    )


def _decode_reply(message):
    if len(message) < 15 or message[:5] != b"\xf0" + MAGIC or message[-1] != 0xF7:
        return None
    try:
        body = json.loads(base64.b64decode(message[14:-1], validate=True))
    except (binascii.Error, ValueError, RecursionError):
        return None
    if isinstance(body, dict) and body.get("v") == VERSION:
        return message[5], message[6:14], body
    return None


class MidiBridge:
    def __init__(self, to_fl, from_fl):
        self._active_call = threading.Lock()
        self._pending = None
        self._heartbeat = None
        self._out = rtmidi.MidiOut(rtmidi.API_LINUX_ALSA, to_fl)
        self._in = rtmidi.MidiIn(rtmidi.API_LINUX_ALSA, from_fl)
        try:
            for name, existing in (
                (to_fl, self._in.get_ports()),
                (from_fl, self._out.get_ports()),
            ):
                if any(label.startswith(f"{name}:{name} ") for label in existing):
                    raise RuntimeError(f"MIDI port {name!r} is already owned")
            self._in.ignore_types(sysex=False)
            self._in.set_callback(self._receive)
            self._out.open_virtual_port(to_fl)
            self._in.open_virtual_port(from_fl)
        except Exception:
            self.close()
            raise

    def close(self):
        self._in.cancel_callback()
        self._in.close_port()
        self._out.close_port()

    def _receive(self, event, _):
        decoded = _decode_reply(bytes(event[0]))
        if decoded is None:
            return
        direction, request_id, reply = decoded
        if direction == HEARTBEAT:
            self._heartbeat = time.monotonic()
        elif direction == RESPONSE:
            pending = self._pending
            if pending is not None and pending[0] == request_id:
                try:
                    pending[1].put_nowait(reply)
                except queue.Full:
                    pass

    def health(self):
        heartbeat = self._heartbeat
        age = None if heartbeat is None else time.monotonic() - heartbeat
        return {"alive": age is not None and age <= 3.0, "heartbeat_age": age}

    def call(self, command, params, timeout):
        if not self._active_call.acquire(blocking=False):
            return {"ok": False, "error": "Another MIDI request is in progress"}
        try:
            if not self.health()["alive"]:
                return {
                    "ok": False,
                    "error": "FL Studio is not sending a MIDI heartbeat",
                }
            request_id = secrets.token_hex(4).encode("ascii")
            frame = _request_frame(request_id, command, params)
            replies = queue.Queue(maxsize=1)
            self._pending = (request_id, replies)
            self._out.send_message(frame)
            try:
                return replies.get(timeout=timeout)
            except queue.Empty:
                return {
                    "ok": False,
                    "error": f"No MIDI reply to {command!r} within {timeout:g}s",
                }
        finally:
            self._pending = None
            self._active_call.release()


class _Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(3)
        try:
            line = self.rfile.readline(MAX_LINE + 1)
            if not line:
                return
            if len(line) > MAX_LINE or not line.endswith(b"\n"):
                raise ValueError("Invalid request length")
            reply = self.server.dispatch(json.loads(line))
            payload = json.dumps(reply, allow_nan=False)
        except (TypeError, ValueError, RecursionError, RuntimeError) as exc:
            payload = json.dumps({"ok": False, "error": str(exc)})
        except OSError:
            return
        try:
            self.wfile.write(payload.encode("utf-8") + b"\n")
        except OSError:
            pass


class MidiService(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def dispatch(self, request):
        if not isinstance(request, dict):
            raise TypeError("Expected a JSON object")
        match request.get("op"):
            case "health":
                return self.midi.health()
            case "call":
                command = request.get("cmd")
                params = request.get("params")
                timeout = request.get("timeout", 6)
                if not isinstance(command, str) or not command:
                    raise ValueError("Expected a MIDI command")
                if params is not None and not isinstance(params, dict):
                    raise ValueError("Expected MIDI parameters as a JSON object")
                if type(timeout) not in (int, float) or not 0 < timeout <= 60:
                    raise ValueError(
                        "MIDI timeout must be greater than zero and at most 60s"
                    )
                return self.midi.call(command, params or {}, timeout)
            case _:
                raise ValueError("Unknown MIDI service operation")


def main():
    to_fl = os.environ.get("FLSTUDIO_MCP_PORT_TO_FL", MIDI_NAME)
    from_fl = os.environ.get("FLSTUDIO_MCP_PORT_FROM_FL", MIDI_NAME)
    with MidiService(("127.0.0.1", port()), _Handler) as server:
        server.midi = MidiBridge(to_fl, from_fl)
        try:
            server.serve_forever()
        finally:
            server.midi.close()


if __name__ == "__main__":
    main()
