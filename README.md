# FL Live MCP

FL Live operates the open FL Studio 2025 or 2026 session on this Linux/Wine machine. It uses the paired FLStudioMCP device and existing user service. It never starts a second FL for a job. The original `fl-studio` client can stay installed.

The server exposes 40 tools. See the [integration results](docs/verification.md) for what was tested on each version.

Start one copy of FL and dismiss Welcome. In a new client session, ask for `fl_status`. Look for `ready: true` (MIDI) and `window.matched: true` (the same FL process in Wine). Then ask for `live_state` and `live_preflight`. From a shell in this directory, the same stdio tools are available through the included client.

```sh
.venv/bin/python client.py list
.venv/bin/python client.py fl_status '{}' live_list '{"kind":"channel"}'
.venv/bin/python client.py fl_catalog '{"query":"Kontakt"}'
.venv/bin/python client.py schema fl_build_song_file
```

## Operating the open session

- [Review and implementation plan](docs/review.md) explains the choices and rejected approaches.
- [Live editing](docs/live.md) covers mixer, routing, global channels, parameters, patterns, steps and transport.
- `fl_insert_plugin` takes an exact path from `fl_catalog`, such as `Generators/Fruity/3x Osc.fst`. For an effect also give the zero-based mixer insert. FL sends the effect to the selected instrument's insert. The server can switch the docked rack to All with `fl_show_all_channels`. It selects an instrument already routed there, checks the Browser command and verifies the resulting slot. It refuses to reroute an existing channel just to load an effect. Check the returned FX chain switch.
- [Piano Roll](docs/notes.md) adds missing notes, including chords, in the selected pattern. It preserves existing notes.
- [Live automation](docs/automation.md) covers Playlist time selection, linking a plugin parameter, fader, pan or tempo, and reading or replacing a curve. The server imports a temporary envelope and asks FL to export it again for verification.
- `fl_import_wav` sends a WAV to the Playlist as an audio clip. FL chooses placement. A reusable copy in FL user data under `Audio/Recorded/FL Live` supplies the media, including after reopening. Keep that file. A failed import can leave the copy in place.
- [Save As and WAV export](docs/windows.md) operate on the open project, including unsaved edits. Split export produces a mix plus mixer stems.
- [Saved projects, measurements and A/B entries](docs/files.md) covers the song specification, template checks, loudness matching and explicit player edits.
- `fl_mix_snapshot` returns JSON for chosen mixer and channel faders, pans, mutes and individual plugin parameters. Keep that JSON to use `fl_restore_mix`. Preview is the default. Apply only in the same project session. Names and indices are checked but two identically named replacements can be indistinguishable. This cannot undo structural edits.
- `fl_save_current` uses FL Save and needs the current project token. Use it only when the user explicitly requests saving. MIDI reports the dirty flag and cannot verify the path. Save As changes which file is open.

The Wine helper targets FL-owned windows. The server sends no desktop-wide keys, moves no system pointer and uses no clipboard. FL may open or raise its own windows, change its internal selection, or block on a dialog. Leave FL menus alone while a job runs. English menu recognition depends on layout, scaling and theme. Inspect any open dialog after a failure. Never retry a timed-out write without reading the affected state.

## Where live control stops

There is no general live Playlist clip editor here. To place, move or remove arbitrary pattern and audio clips at exact positions, or replace a pattern’s notes wholesale, use `fl_build_song_file` with an existing saved rack and a new destination. That is an explicit disk operation. It leaves FL's open project alone. The server cannot operate arbitrary custom plugin interfaces, load every internal sample library, or guarantee an undo of every operation. Use the existing bridge for any older tools you still need.

The Browser reports the highlighted caption and type, without a canonical file path. The server refuses differing same-named Installed presets. A plugin alias can make the post-load identity check fail after insertion. Inspect the rack before retrying. Window tools compare the Wine drive identity and FL process with the MIDI session, and pin the window throughout the call. A person or another client can still interfere with FL during a job.

## Installation on this machine

Requires Python 3.12 via uv, the installed v2 MIDI bridge and its existing device pairing, Wine, MinGW-w64, FFmpeg and Tesseract with English data. The installer checks the original device script hash, appends named handlers and can remove them without replacing the original script. It refuses unfamiliar or locally changed code. Rerunning upstream setup may remove the extension.

```sh
cd ~/Projects/fl-live-mcp
uv sync --frozen
make -C native
.venv/bin/python -m pytest -q
.venv/bin/python install_controller.py
codex mcp add fl-live -- "$PWD/run"
cd "$HOME/Music Stuff"
claude mcp add -s local fl-live -- "$HOME/Projects/fl-live-mcp/run"
```

Reload the controller or launch FL after installation. Start a fresh MCP client session for discovery. Codex registration is per user and Claude registration is local to Music Stuff. The existing user service owns MIDI. No new listening service is installed. The upstream loopback daemon trusts local processes, so keep its port private. Only new clients share the per-port operation lock. Each request uses a fresh connection. Multi-call edits use the controller's project token. Individual changes can survive an interrupted job.

To disconnect, remove `fl-live` with `codex mcp remove fl-live` and, in Music Stuff, `claude mcp remove -s local fl-live`. Run `.venv/bin/python install_controller.py --remove` here and reload the controller. Leave the existing daemon and device pairing in place for the old client. See the [upstream MIT notice](docs/upstream-LICENSE.txt).
