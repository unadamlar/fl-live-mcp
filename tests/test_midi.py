import base64
import json

from fl_live import midi


def _reply(direction, request_id, **body):
    payload = base64.b64encode(json.dumps({"v": 2, **body}).encode())
    return b"\xf0\x7dMCP" + bytes([direction]) + request_id + payload + b"\xf7"


def test_midi_replies_match_the_request_and_timed_out_commands_are_not_replayed(
    monkeypatch,
):
    class Port:
        def __init__(self, *_):
            pass

        def get_ports(self):
            return []

        def ignore_types(self, **kwargs):
            assert kwargs == {"sysex": False}

        def set_callback(self, callback):
            self.receive = callback

        def open_virtual_port(self, name):
            assert name == "Test"

        def send_message(self, frame):
            assert frame.startswith(b"\xf0\x7dMCP\x01")
            sent.append(frame)
            if len(sent) == 1:
                bridge._in.receive((_reply(2, b"00000000", ok=True), 0), None)
                return
            bridge._in.receive(
                (_reply(2, sent[0][6:14], ok=True, data="late"), 0), None
            )
            bridge._in.receive(
                (_reply(2, frame[6:14], ok=True, data="current"), 0), None
            )

    sent = []
    monkeypatch.setattr(midi.rtmidi, "MidiOut", Port)
    monkeypatch.setattr(midi.rtmidi, "MidiIn", Port)
    bridge = midi.MidiBridge("Test", "Test")
    assert not bridge.health()["alive"]
    bridge._in.receive((_reply(3, b"00000000"), 0), None)
    assert bridge.health()["alive"]

    assert not bridge.call("first", {}, 0.01)["ok"]
    assert len(sent) == 1
    assert bridge.call("second", {"name": "ä"}, 0.01)["data"] == "current"
    assert len(sent) == 2
    assert json.loads(base64.b64decode(sent[1][14:-1])) == {
        "v": 2,
        "cmd": "second",
        "params": {"name": "ä"},
    }
