# Integration checks on 2026-12-10

These checks used FL Studio 25.2.5 build 5319 on Wine, English UI, disposable projects on private Xvnc displays. Each MCP request operated in the FL instance already open on that display. The extra test prefixes and daemons are unnecessary for normal use.

| Check | Observation |
| --- | --- |
| MIDI and indexing | The test rack exposed 53 channels with 15 visible. Global reads, naming, controls and parameter pages worked outside that visible subset. |
| Levels and routing | An unused insert reached −5.994 dB for a −6 dB request. Fruity Balance reached a displayed −4 dB. An impossible display search restored the original value. Tests also exercised a send and the linked-track refusal. |
| Browser | Loaded 3x Osc, Kontakt 7, Fruity Balance, Fruity Reeverb 2 and Ampknob BDH III. Selecting a mixer insert alone was insufficient. An instrument already routed to the destination worked. Browser-only confirmation sometimes stalled with another app active, so production confirms the checked popup using a window message. |
| Automation | Created a linked Balance volume clip, mixer fader, pan and tempo clips. Imported a four-point curved envelope, reopened the saved project and read the four points. Replaced them via MCP with three points at beats 0, 1.5 and 4. FL re-exported values 0.4, 0.95 and 0.5 with middle tension −0.3 within floating-point precision. |
| WAV import | The Browser's audio clip command created a new audio channel. FL retained the imported sample in a saved project. |
| Save | FL Save cleared the dirty flag and changed the disposable project's file on disk. Save As produced a new FLP with a live tempo edit from 175 to 178 BPM. |
| Render | A 77.005-second stereo float mix and 35 split WAVs were produced. Signal was checked in the mix and a drum bus. See [window checks](windows.md). |
| Desktop isolation | A separate GTK window kept focus during background tests. Covering FL controls can prevent recognition. Native KDE Wayland desktop behavior was not tested directly. |
| File builds | Playback revealed an initialized tempo overriding the project tempo. Updating both made 172 BPM persist. New notes and audio clips produced signal and automation moved the fader. See [file checks](files.md). |
| Recovery | Concurrent jobs encountered the lock. Mismatched captions stopped before confirmation. The server reports uncertain writes for inspection and never restarts the user's FL. |

Run `.venv/bin/python -m pytest -q` for repeatable automated checks. These tests use mocks and local file fixtures. They do not operate the user's open session.

## FL Studio 26.2.1 build 5875

The second pass used the same design with the 2026 installation in disposable Wine prefixes. Both versions matched their MIDI session to the correct Wine window. A final 2025 run also read four curve points, saved the open project under a new name and rendered a 48 kHz float WAV.

- A filtered 2026 rack exposed 36 of 52 channels. Selecting a hidden instrument could silently leave no actual selection. The new group navigation exposed all 52. FL then inserted Fruity Balance on insert 4. A chained run added another Balance, created its linked volume clip and imported a WAV as a new audio channel.
- FL re-exported a three-point automation envelope with beats 0, 1.5 and 4, values 0.2, 0.95 and 0.5, and middle tension −0.3. The saved FLP reader found the same curve.
- Piano Roll chord insertion, a repeated request and targeting a filtered-out instrument passed. The same menu-opening change was exercised on both versions. See [note checks](notes.md).
- A sparse fixture reported one pattern even though its populated pattern was 99. Listing found 99 and appending created 100. The generated 2026 FLP reopened at 172 BPM with pattern, audio and automation placements. During playback the linked fader rose from 0.178 at tick 47 to 0.631 at tick 338. See [file checks](files.md) for the changed 88-byte Playlist layout.
- Save As preserved a live tempo edit. A mix and four split files rendered while a separate app retained focus. A trial warning during another save and a driver error during a 2025 render demonstrated why a sent command cannot count as success. The window helper now reports those dialogs and leaves them open. See [window checks](windows.md).
- These runs did not exercise the user's desktop session or edit their songs. A fresh client can run `fl_status` without changing the open project. MIDI readiness and a matched window establish the connection. Individual tools still check the UI they need.
