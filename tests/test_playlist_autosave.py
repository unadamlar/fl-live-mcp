from types import SimpleNamespace

import pytest

from fl_live import playlist_autosave as auto


class Session:
    title = "Covered.flp - FL Studio 2026"

    def __init__(self, path):
        self.path = path

    def run(self, action):
        assert action == "last-backup"
        return self.path.encode()


@pytest.mark.parametrize(
    "filename",
    [
        "Covered (overwritten on 12-11-2026 at 23h10).flp",
        "Other (autosaved on 12-11-2026 at 23h10).flp",
        "Covered.flp",
    ],
)
def test_watch_excludes_unrelated_files(filename):
    assert auto._reported_path(Session("C:\\Backup\\" + filename), "Covered") is None


def test_watch_requires_new_snapshot_and_same_project(monkeypatch, tmp_path):
    p = (
        tmp_path
        / "dosdevices/c:/Backup/Covered (autosaved on 12-11-2026 at 23h10)_2.flp"
    )
    p.parent.mkdir(parents=True)
    p.write_bytes(b"old snapshot")
    session = Session("C:\\Backup\\" + p.name)
    monkeypatch.setattr(auto.win._WindowSession, "connect", lambda: session)
    monkeypatch.setattr(auto, "wine_prefix", lambda: tmp_path)
    monkeypatch.setattr(auto, "_watch_file", lambda: tmp_path / "watch.json")
    monkeypatch.setattr(
        auto,
        "call",
        lambda cmd, args=None: {"project_token": "fixture", "loading": False},
    )
    first = auto.fl_playlist_watch_autosave("fixture")
    assert auto.fl_playlist_watch_autosave("fixture", first["watch_id"]) == first
    with pytest.raises(ValueError):
        auto.fl_playlist_watch_autosave("other", first["watch_id"])
    with pytest.raises(ValueError):
        auto.fl_playlist_watch_autosave("fixture", "replaced")
    with pytest.raises(ValueError, match="observed"):
        auto._AutomaticCheckpoints(first["watch_id"], "fixture", session, 10)


def test_refuses_ambiguous_window_title():
    with pytest.raises(ValueError, match="named FLP"):
        auto._project_name(SimpleNamespace(title="FL Studio 2026"))


def test_unsaved_checkpoints_never_call_project_save(monkeypatch, tmp_path):
    from fl_live import playlist_edit

    def unexpected_save(*args):
        pytest.fail("A no-save checkpoint requested Save")

    monkeypatch.setattr(playlist_edit, "_save", unexpected_save)
    monkeypatch.setattr(
        playlist_edit.playlist_undo, "attach", lambda result, *a: result
    )
    image = SimpleNamespace(path=tmp_path / "autosave.flp")
    target = SimpleNamespace(read=lambda token: image, watch_id="watch")
    assert playlist_edit._checkpoint(target, "token") is image
    result = playlist_edit._finish(
        {"verified": True}, image, image, {}, "token", target
    )
    assert result == {
        "verified": True,
        "snapshot_path": str(image.path),
        "watch_id": "watch",
    }


def test_unsaved_edit_rejects_intervening_history_before_read(monkeypatch, tmp_path):
    path = tmp_path / "watch.json"
    auto._store(
        path,
        {
            "id": "watch",
            "token": "token",
            "name": "Covered",
            "observed": {"editable": True, "history": {"generation": 1}},
        },
    )
    monkeypatch.setattr(auto, "_watch_file", lambda: path)
    monkeypatch.setattr(auto, "call", lambda *args: {"generation": 2})
    target = auto._AutomaticCheckpoints("watch", "token", Session(""), 10)
    with pytest.raises(ValueError, match="history changed"):
        target.read("token")


def test_autosave_rollback_uses_only_bound_checkpoints(monkeypatch, tmp_path):
    from fl_live import playlist_edit, playlist_undo

    target = tmp_path / "receipt"
    monkeypatch.setattr(playlist_undo, "_receipt_file", lambda: target)
    monkeypatch.setattr(playlist_undo, "_fingerprint", lambda image: image.name)
    monkeypatch.setattr(playlist_edit, "_revision", lambda image: image.name)
    monkeypatch.setattr(
        playlist_edit, "_save", lambda *a: pytest.fail("Unexpected project save")
    )
    before = SimpleNamespace(name="before", path=tmp_path / "initial.flp")
    after = SimpleNamespace(name="after", path=tmp_path / "edited.flp")
    stream = iter([after, before])
    watch = SimpleNamespace(watch_id="watch", read=lambda token: next(stream))
    state = {"count": 2, "last": 0}

    def call(command, params=None):
        if command == "studio_playlist_history":
            return state
        assert command == "studio_playlist_undo_step" and params == {"expected": state}

    monkeypatch.setattr(playlist_undo, "call", call)
    result = playlist_edit._finish(
        {"verified": True}, before, after, {"count": 1, "last": 0}, "token", watch
    )
    key = result["undo_receipt"]
    with pytest.raises(ValueError, match="matching"):
        playlist_undo._rollback(tmp_path / "song.flp", "token", key)
    restored = playlist_undo._rollback(watch, "token", key)
    assert (
        restored["verified"]
        and restored["watch_id"] == "watch"
        and "saved_path" not in restored
    )
    with pytest.raises(ValueError, match="unused"):
        playlist_undo._rollback(watch, "token", key)
