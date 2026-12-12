from unittest.mock import Mock

import pytest
from PIL import Image

from fl_live import kontakt


@pytest.fixture
def library(monkeypatch, tmp_path):
    root = tmp_path / "My library"
    root.mkdir()
    monkeypatch.setenv("FL_LIVE_KONTAKT_ROOT", str(root))
    for name in ("Oud.nki", "Saz.NKI", "Saz 2.nki", "Notes.txt"):
        (root / name).touch()
    outside = tmp_path / "Private.nki"
    outside.touch()
    (root / "Outside.nki").symlink_to(outside)
    return root


def test_catalog_is_scoped_and_paginated(library):
    assert kontakt.fl_kontakt_library("sAZ", limit=1) == {
        "total": 2,
        "instruments": ["Saz 2.nki"],
        "next_start": 1,
    }
    assert kontakt.fl_kontakt_library("saz", start=1)["instruments"] == ["Saz.NKI"]
    assert kontakt.fl_kontakt_library()["total"] == 3
    assert kontakt._instrument(library, "Oud.nki") == library / "Oud.nki"


@pytest.mark.parametrize(
    "name", ["/Oud.nki", "../Private.nki", "Outside.nki", "Notes.txt", r"..\Oud.nki"]
)
def test_invalid_path_never_inserts(name, library, monkeypatch):
    insert = Mock()
    monkeypatch.setattr(kontakt.studio, "fl_insert_plugin", insert)
    with pytest.raises(ValueError):
        kontakt.fl_add_kontakt_instrument(name, "project")
    insert.assert_not_called()


def test_reject_unrecognized_layout():
    with pytest.raises(RuntimeError, match="Files icon"):
        kontakt._scale(Image.new("RGB", (1536, 960)))


def test_refuse_other_editor(monkeypatch):
    states = iter(
        [
            {"focused": "Kontakt 7 #20", "popup": False},
            {"count": 8, "last": "Kontakt 7 #2", "plugin": "Kontakt 7"},
        ]
    )
    monkeypatch.setattr(kontakt, "call", lambda *_: next(states))
    with pytest.raises(RuntimeError, match="focus"):
        kontakt._scope(7, "token")


def test_no_replay_after_kontakt_warning(monkeypatch, library):
    session = Mock()
    session.run.return_value = b"0"
    monkeypatch.setattr(kontakt.windows._WindowSession, "connect", lambda: session)
    monkeypatch.setattr(kontakt.windows, "_wine_path", str)
    monkeypatch.setattr(kontakt.windows, "_require_idle_project", lambda: None)
    state = {"project_token": "T", "loading": False, "popup": False}
    monkeypatch.setattr(kontakt, "call", lambda *_: state)
    insert = Mock(return_value={"channel": 9})
    monkeypatch.setattr(kontakt.studio, "fl_insert_plugin", insert)
    load = Mock(side_effect=RuntimeError("Content Missing"))
    monkeypatch.setattr(kontakt, "_load", load)
    with pytest.raises(RuntimeError, match="channel 9.*Content Missing"):
        kontakt.fl_add_kontakt_instrument("Oud.nki", "T")
    insert.assert_called_once()
    load.assert_called_once()
    session.run.return_value = b"1"
    with pytest.raises(ValueError, match="Close other"):
        kontakt.fl_add_kontakt_instrument("Oud.nki", "T")
    insert.assert_called_once()
