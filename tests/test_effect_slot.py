from unittest.mock import Mock

import pytest

from fl_live import effect_slot as fx


@pytest.fixture
def receipt(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    before = {"next_start": None, "fx_enabled": True, "items": [{"plugin": None}]}
    after = {**before, "items": [{"plugin": "Fruity Balance", "mix": 1.0}]}
    chain = Mock(return_value=after)
    values = Mock(return_value=[0.5, 0.8])
    history = {"count": 4, "generation": 5, "last": 0}
    commands = Mock(return_value=history)
    monkeypatch.setattr(fx, "_chain", chain)
    monkeypatch.setattr(fx, "_values", values)
    monkeypatch.setattr(fx, "call", commands)
    monkeypatch.setattr(fx.time, "sleep", lambda _: None)
    result = {"mixer": 12, "slot": 0}
    fx._attach(result, "P", before, {"count": 3, "generation": 4, "last": 0})
    commands.reset_mock()
    return result["undo_receipt"], before, after, chain, values, commands, history


@pytest.mark.parametrize("change", ["effect", "chain", "history", "project"])
def test_stale_mixer_undo_refused(receipt, change):
    key, before, _, chain, values, commands, history = receipt
    if change == "effect":
        values.return_value = [0.5, 0.7]
    elif change == "chain":
        chain.return_value = before
    elif change == "history":
        commands.return_value = {**history, "generation": 6}
    with pytest.raises(ValueError):
        fx.fl_rollback_mixer_effect("other" if change == "project" else "P", key)
    assert all(c.args[0] == "studio_playlist_history" for c in commands.call_args_list)


@pytest.mark.parametrize("restored", [True, False])
def test_one_shot_verified_by_chain_and_cursor(receipt, restored):
    key, before, after, chain, _, commands, history = receipt
    chain.side_effect = [after, before if restored else after]
    commands.side_effect = [history, {}, {}, {**history, "last": 1}]
    assert fx.fl_rollback_mixer_effect("P", key)["verified"] is restored
    with pytest.raises(ValueError, match="unused"):
        fx.fl_rollback_mixer_effect("P", key)
    assert [c.args[0] for c in commands.call_args_list].count(
        "studio_mixer_effect_undo"
    ) == 1
