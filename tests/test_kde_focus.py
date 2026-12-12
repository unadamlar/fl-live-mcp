import pytest

from fl_live import kde_focus as kde


@pytest.mark.parametrize(
    "original",
    [
        None,
        "",
        "[General]\nrules=\n",
        "[General]\nOrder=one,two\n\n[one]\ntitle=a\n[two]\ntitle=b\n",
    ],
)
def test_scoped_rule_restores_exact_configuration_on_failure(
    tmp_path, monkeypatch, original
):
    path = tmp_path / "kwinrulesrc"
    if original is not None:
        path.write_text(original)
    reloads = []
    monkeypatch.setattr(kde, "_reload", lambda: reloads.append(kde._read(path)))
    with pytest.raises(RuntimeError, match="render failed"), kde._rule(path):
        live = path.read_text()
        assert "wmclass=fl64.exe\nwmclassmatch=1" in live
        assert "acceptfocus=false" in live
        if original and "one,two" in original:
            assert ",one,two\n" in live
        raise RuntimeError("render failed")
    assert reloads == [live, original]
    assert kde._read(path) == original


def test_keeps_other_rule_edits_during_job(tmp_path, monkeypatch):
    path = tmp_path / "kwinrulesrc"
    path.write_text("[General]\nOrder=one\n\n[one]\ntitle=old\n")
    monkeypatch.setattr(kde, "_reload", lambda: None)
    with kde._rule(path):
        path.write_text(
            path.read_text().replace("title=old", "title=new")
            + "\n[two]\ntitle=added\n"
        )
    assert (
        path.read_text().strip()
        == "[General]\nOrder=one\n\n[one]\ntitle=new\n\n[two]\ntitle=added"
    )


def test_rejects_duplicate_and_unknown_config():
    with pytest.raises(RuntimeError, match="already exists"):
        kde._insert(kde._insert("", "one"), "two")
    for value in [
        "[General]\nrules=legacy\n",
        "[General]\nOrder=one\nOrder=two\n",
        "other",
    ]:
        with pytest.raises(ValueError):
            kde._insert(value, "one")


def test_foreground_fl_stops_before_change(monkeypatch):
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    monkeypatch.setattr(kde, "_kwin", lambda method: "KWin version: 6.8.4")
    answers = iter(["active window 0x11", 'WM_CLASS = "fl64.exe"'])
    monkeypatch.setattr(kde.subprocess, "check_output", lambda *a, **k: next(answers))
    with pytest.raises(RuntimeError, match="foreground"):
        kde._check_desktop()
