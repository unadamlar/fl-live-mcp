# FL Live MCP

FL Live operates the open FL Studio 2025 or 2026 session on Linux under Wine. Its `fl-live-midi.service` owns the ALSA ports for the paired FLStudioMCP device. It never starts a second FL for a job.

The server exposes 59 tools. See the [integration results](docs/verification.md) for what was tested on each version.

Start one copy of FL and dismiss Welcome. In a new client session, ask for `fl_status`. Look for `ready: true` (MIDI) and `window.matched: true` (the same FL process in Wine). If the status reports `window.kde_desktop_locked`, unlock KDE before testing GUI operations. Then ask for `live_state` and `live_preflight`. From a shell in this directory, the same stdio tools are available through the included client.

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
- With Kontakt 7, search local instruments using `fl_kontakt_library`. Pass an exact relative NKI path and the current project token to `fl_add_kontakt_instrument`. It inserts a new channel and checks the loaded rack header. [Kontakt setup and limits](docs/kontakt.md)
- Focus the docked Playlist with playback stopped. `fl_playlist_view` returns its image. `fl_probe_playlist_clip` reads FL's displayed start and duration at a visible clip in Draw mode. Use image-local pixels and the image dimensions. From the shell, `.venv/bin/python client.py playlist-view /tmp/playlist.png` writes a new PNG. [Playlist checks and limits](docs/verification.md#live-playlist-clips-in-fl-studio-2621)
- With explicit permission to save the open FLP, call `fl_playlist_inspect_and_save` with its absolute Linux path and the token from `fl_status`. It returns the active arrangement, a revision, and clip IDs in saved stacking order. Pass that revision, arrangement, token and path to `fl_playlist_edit_and_save`. For example, add `{"action":"place","pattern":1,"track":5,"tick":0}` for the current Pattern 1. To place an existing Audio Clip or Automation Clip, supply its zero-based channel index instead, for example `{"action":"place","channel":4,"track":6,"tick":96}`. FL Live chooses the named source from its type section in the Clip Source menu. Audio placement requires a lane with no later audio clip because FL can alter its fade when clips overlap. Use `{"action":"move","clip_id":7,"track":3,"tick":96}` or `{"action":"delete","clip_id":7}` with an ID from the current inspection. Each checkpoint saves pending project edits. A move can involve several saves. Inspect the returned changes and use a fresh inspection after a partial edit or error. [Supported edits and fixture results](docs/verification.md#verified-edits-with-explicit-save)
- On FL 26.2.1, `fl_playlist_watch_autosave` starts a watch for the next automatic backup of the named open project. Poll with the same project token and watch ID. An observed result includes clip IDs, selection, the active arrangement, snapshot path, digest and revision. With autosave disabled the watch stays pending. If `usable_for_edit` is true, pass that watch ID, revision, arrangement, and project token to `fl_playlist_edit_unsaved` with the same placement, move or deletion arguments as the edit-and-save tool. Each selection or edit waits for another automatic backup. Set `checkpoint_timeout_seconds` to cover the configured FL interval. FL can skip backups after selection-only changes. Placement, movement and deletion passed live checks in a named project with a one-minute backup interval. A timeout can leave a partial edit. Inspect a fresh backup before retrying. These tools leave the user's autosave settings under their control.
- Use `fl_playlist_edit_group_and_save` to move or delete an entire group by its group ID and a visible member ID. Move coordinates describe the destination of that member. When an edit returns an `undo_receipt`, pass it to `fl_rollback_playlist_edit_and_save` with the same project token and path to restore and verify the preceding Playlist state. Each checkpoint saves pending changes.
- `fl_playlist_edit_group_unsaved` uses the same group and anchor arguments with an observed autosave watch. For a verified unsaved edit with a receipt, give its watch ID, project token and receipt to `fl_rollback_playlist_edit_unsaved`. Each checkpoint waits for a new automatic backup.
- To remove one of two overlapping Audio Clips and clear the corresponding fade on the survivor, choose `action="delete"` and explicitly set `remove_crossfade=true`. The lane must contain only this pair and both fade durations must match the overlap. The default continues to refuse changes to a neighbouring clip.
- Use `fl_insert_mixer_effect` to insert a uniquely named favorite effect into an explicitly empty slot, including on a bus without a routed instrument. Mixer and slot indices are zero-based. For Fruity Balance, supply the project token to request an undo receipt. If FL records one new undo step, pass the returned receipt and token to `fl_rollback_mixer_effect` before making other edits.
- [Piano Roll tools](docs/notes.md) add missing notes, inspect a channel score, and replace individual properties of existing notes without saving the project.
- [Live automation](docs/automation.md) covers Playlist time selection, linking a plugin parameter, fader, pan or tempo, and reading or replacing a curve. The server imports a temporary envelope and asks FL to export it again for verification.
- `fl_import_wav` sends a WAV to the Playlist as an audio clip. FL chooses placement. A reusable copy in FL user data under `Audio/Recorded/FL Live` supplies the media, including after reopening. Keep that file. A failed import can leave the copy in place.
- [Save As and WAV export](docs/windows.md) operate on the open project, including unsaved edits. Split export produces a mix plus mixer stems.
- [Saved projects, measurements and A/B entries](docs/files.md) covers the song specification, template checks, loudness matching and explicit player edits.
- `fl_mix_snapshot` returns JSON for chosen mixer and channel faders, pans, mutes and individual plugin parameters. Keep that JSON to use `fl_restore_mix`. Preview is the default. Apply only in the same project session. Names and indices are checked but two identically named replacements can be indistinguishable. This cannot undo structural edits.
- `fl_save_current` uses FL Save and needs the current project token. Use it only when the user explicitly requests saving. MIDI reports the dirty flag and cannot verify the path. Save As changes which file is open.

For a background export on KWin 6.8 Wayland with Wine X11, put another application in front and pass `preserve_kde_focus=true` to `fl_render_wav`. This temporarily changes KWin Window Rules for all fl64.exe windows and loads a KWin script to hide new export menus and dialogs. See [KDE background export](docs/windows.md#kde-background-export) for requirements and cleanup.

The Wine helper targets FL-owned windows. The server sends no desktop-wide keys, moves no system pointer and uses no clipboard. Without the optional guard a WAV export took focus on KDE Wayland. FL may open or raise its own windows, change its internal selection, or block on a dialog. Leave FL menus alone while a job runs. English menu recognition depends on layout, scaling and theme. Inspect any open dialog after a failure. Never retry a timed-out write without reading the affected state.

## Where live control stops

For offscreen edits or replacing a pattern’s notes wholesale, use `fl_build_song_file` with a saved rack and a new destination. That tool writes a separate file on disk. The server cannot operate arbitrary custom plugin interfaces, load every internal sample library, or guarantee an undo of every operation.

The Browser reports the highlighted caption and type, without a canonical file path. The server refuses differing same-named Installed presets. A plugin alias can make the post-load identity check fail after insertion. Inspect the rack before retrying. Window tools compare the Wine drive identity and FL process with the MIDI session, and pin the window throughout the call. A person or another client can still interfere with FL during a job.

## Installation on Linux with Wine

The example user service expects the checkout at `~/Projects/fl-live-mcp`. Set `FL_SETTINGS` to the intended FL Studio Settings directory if multiple Wine profiles have separate settings.

Requires Python 3.12 via uv, ALSA sequencer, Wine, MinGW-w64, FFmpeg and Tesseract with English data. Window automation expects English menus. The optional KWin guard uses qdbus6 and xprop. The installer supplies the [MIT-licensed controller base](docs/upstream-LICENSE.txt) and appends the FL Live handlers. It verifies an existing controller and preserves the existing pairing.

```sh
git clone https://github.com/unadamlar/fl-live-mcp.git ~/Projects/fl-live-mcp
cd ~/Projects/fl-live-mcp
uv sync --frozen
make -C native
.venv/bin/python -m pytest -q
.venv/bin/python install_controller.py
systemctl --user enable --now "$PWD/systemd/fl-live-midi.service"
codex mcp add fl-live -- "$PWD/run"
hermes mcp add fl-live --command "$PWD/run"
cd /path/to/your/music/project
claude mcp add -s local fl-live -- "$HOME/Projects/fl-live-mcp/run"
```

Start the service before launching FL. In a fresh Wine setup, use FL's MIDI settings to enable the `FLStudioMCP - FLStudioMCP` input, select the `FLStudioMCP` controller, and assign input and output to port 10. Run `fl_status` from the client. If the MIDI service restarts while FL is open, use `aconnect -l` to identify the ports. Connect the service's ALSA output to `WINE ALSA Input` and `WINE ALSA Output` to the service's ALSA input.

Codex registration is per user, Claude registration is local to your music project, and Hermes registration is per profile. `hermes mcp test fl-live` checks tool discovery. The MIDI service listens on IPv4 loopback port 9787 and serves the stdio MCP clients on this machine. Each client shares the per-port operation lock and multi-call edits use the controller's project token.

To disconnect FL Live, remove the relevant MCP registration with `codex mcp remove fl-live`, `hermes mcp remove fl-live`, or, from your music project, `claude mcp remove -s local fl-live`. To stop the MIDI service, use `systemctl --user disable --now fl-live-midi.service`. Run `.venv/bin/python install_controller.py --remove` to restore the controller base on disk.
