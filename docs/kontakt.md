# Kontakt 7 instruments

Use FL Studio with the English Kontakt 7 VST3 installed under `Generators/VST3/Kontakt 7.fst`. The library search lists local NKI files under `~/Plugins/Kontakt 7`. Set `FL_LIVE_KONTAKT_ROOT` in the MCP server environment to use a different directory. No library content is distributed with this project.

1. Check `fl_status`, `live_state` and `live_preflight`. Stop playback. Close other Kontakt editors. The new instance must open to the default browser with the Files icon visible.
2. Call `fl_kontakt_library` with a query such as `{"query":"Middle East Saz"}`. Follow `next_start` for more results. This is a read-only file search. It cannot determine whether samples are present or licensed.
3. Call `fl_add_kontakt_instrument` with the exact relative path and current token, for example `{"instrument":"Middle East/Instruments/Saz.nki","project_token":"<current token>"}`. If the rack title differs from the filename stem, also provide `expected_title`.

FL Live inserts a new channel. It verifies the plugin window, English menu and Load dialog, then checks the instrument title twice and confirms the FL channel identity. This verifies the rack display. To check for sound, use notes in the instrument's playable range and measure a render.

The tested configurations are the docked editor at 150% and a detached editor at 100% in FL 26.2.1 under Wine X11. Other layouts or unreadable titles can fail verification. A failure can leave a newly inserted channel, editor or warning. Check FL before another request. A Content Missing warning requires locating the samples in Kontakt. The tool leaves that decision to the user and never saves the project.
