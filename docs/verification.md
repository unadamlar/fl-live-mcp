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

## Live Playlist clips in FL Studio 26.2.1

On 2026-12-11 a disposable project ran at 96 PPQ under Wine on a private display. Two Pattern 1 instances occupied the same four beats on track 2, starting at beat 4 (zero-based). The live module listings for `playlist` and `arrangement` exposed track controls, Performance Mode blocks and time selection. Neither listing exposed an arrangement clip iterator.

`fl_playlist_view` returned a 1287 × 878 PNG through MCP. At two horizontal zoom levels, `fl_probe_playlist_clip` returned start `2:01:00` and length `1:00:00`. It first reads a fresh ruler hint and then the clip hint. A probe over blank grid returned an error. The helper sends a hover message to the docked Playlist window and leaves the system pointer in place. FL supplies the displayed timing. The values use FL’s bar, step and tick display.

The following test gestures went to the Playlist window. After each edit, FL saved the disposable project to a new test path so the complete clip lists could be compared.

| Gesture | FLP readback |
| --- | --- |
| Place Pattern 1 on track 3 | One new clip at beat 8, length 4. Both original clips remained on track 2. |
| Drag in 12 increments toward track 4 | Clip stopped on track 3 at beat 8.5. FL processed only part of the intended displacement. Pressing the clip menu arrow separately opened its menu. |
| Drag the clip body with a single motion message between button down and up | The same clip moved from track 3, beat 8.5 to track 4, beat 12.5. Its length remained 4 beats. |
| Delete at the two stacked instances on track 2 | One instance disappeared. The surviving instance gave exactly the previous timing hint. |
| Clone the arrangement in FL and delete from the clone | Both arrangements initially held two clips. The original retained two and the clone retained one. The live timing hint and project token had been identical across the arrangement switch. |

The probe observes the visible surface. Clip identity, hidden overlaps, source offsets and the active arrangement still need independent live readback before structural edits can be verified without saving. This run covered pattern clips in the English docked 26.2.1 interface.

## Verified edits with explicit Save

A second run on 2026-12-11 used the registered MCP operations against a disposable, open FL Studio 26.2.1 project at 96 PPQ. FL saved its current file throughout. FLP event 100 identified the active arrangement. Within each arrangement the four bytes at clip-record offset 32 identified each instance. IDs can repeat in another arrangement or change when a project reopens. The operation checks the project token, arrangement and revision on a fresh save before editing.

| Requested operation | Readback from FL |
| --- | --- |
| Place Pattern 1 at tick 0 on tracks 5 and 2 | Two new 384-tick clips, IDs 6 and 7. |
| Move ID 6 onto ID 7 | Both occupied track 2, tick 0. FL Select marked both IDs at that point. Draw taps changed their order, with the front clip last. |
| Delete the covered ID 6 | ID 7 survived with the same clip data. The cloned arrangement retained its clips. |
| Move ID 7 to track 3, tick 96 | ID 7 moved from track 2, tick 0. Its source, length and source window matched. |
| Move and delete an existing automation clip | ID 11 moved from track 3 to track 4 at tick 0, length 768, then its deletion removed only ID 11. |
| Delete an existing audio clip | Only ID 10 disappeared, with a recorded length of 526 ticks before deletion. |

The editor reads FL's own lane names and ruler hints. It selects a stack, checks every selected ID, deselects and brings the target to the front before a direct gesture. For an isolated clip it uses FL's Shift up/down commands to move between lanes. A multi-lane drag once stopped one lane short. Each structural step is saved and checked. Results identify all observed clip deltas, changed source data (pattern notes, sample paths and automation points), and changes in the relative order of surviving coincident clips. A failed operation may have saved a partial edit. Inspect again before retrying.

Use the stopped, focused, docked English Playlist with visible, uniquely named lanes and bar/step/tick display. Zoom until the target tick and clip body are addressable. Placement requires an empty point. See the Clip Source checks below for pattern, audio and automation placement. Existing ungrouped clips can be addressed by ID. For a partial overlap the single-clip editor chooses the widest exposed section and checks the grip margins. For a completely covered clip, the editor can select by source and verify the selected instance ID before editing. Grouped instances use the group editor. Layer selection, active tool and stack order can change during targeting. Use `fl_playlist_file_inventory` and `fl_compare_playlist_files` for read-only inspection of existing checkpoints from the same session.

### Clip Source after reopening a project

On reopening the disposable FLP, the Playlist title showed Bass Auto while the picker highlighted Pattern 1. With the Select/Draw preflight, clicking track 2 at tick 0 added Pattern 1 (384 ticks). Explicitly choosing Bass Auto in the Clip Source menu and using the same preflight placed channel 5 (768 ticks). The restored caption alone could not establish the Draw source. The manual describes this menu as the control for choosing which clip to insert. [Image-Line Playlist manual](https://www.image-line.com/fl-studio-learning/fl-studio-online-manual/html/playlist.htm)

The live tool now reads the source name and type, locates that exact menu section and row, highlights it using menu navigation, confirms it with Return, and reads the resulting caption before drawing. Direct button messages in this popup could commit the previously highlighted row. Duplicate names within a channel type, unreadable menus and occupied hit points stop the placement.

| MCP request in FL Studio 26.2.1, 96 PPQ | FL readback |
| --- | --- |
| Reverse Crash, channel 4, track 6, tick 96 | ID 11, audio channel 4, length 526 ticks |
| Bass Auto, channel 5, track 7, tick 48 | ID 12, automation channel 5, length 768 ticks |
| Pattern 1 after Bass Auto, track 1, tick 96 | ID 13, pattern 1, length 384 ticks |

Each successful request added exactly one instance to arrangement 0. FL’s saved data showed the requested source and position, with other clip records, stack order, pattern notes, sample paths and automation points preserved.

In a separate overlap test, adding Reverse Crash at tick 48 before another Reverse Crash at tick 96 changed the existing clip record as well. The verifier reported both deltas and returned false. Audio placement now rejects a lane with a later audio clip before drawing. FL supplies the authoritative new clip length on readback.

## Piano Roll, group edits, undo and mixer slots on 26.2.1

- A two-note score contained pitches 60 and 62 at ticks 0 and 96. Replacing the first with pitch 71 at tick 144 and raw velocity 80 produced exactly the expected score on a separate inspection. FL retained the other note and a separate channel’s score. Reusing the earlier revision failed. The FLP on disk stayed byte-identical throughout the note test.
- Group 1 contained clip IDs 1 and 8. Moving the anchor one lane and 48 ticks moved both instances by those amounts. Deleting the group removed exactly those IDs. A receipt restored both IDs, their original positions and the recorded source and stack state. The combined move required two FL Undo commands.
- A 768-tick automation clip on track 3 was partly covered by a grouped pattern from tick 48. Deleting the automation clip by ID removed exactly that instance. One undo restored it. A second attempt to use the same receipt failed. In a separate run, an independent FL Undo changed the history before rollback. The tool rejected the outstanding receipt.
- Fruity Balance loaded into the fourth slot of insert 12, which had no routed instrument. The other nine slots matched their initial state. A second request for the occupied slot was refused.

These checks used a disposable project in a private Wine session, with the docked English interface.

## KDE Wayland render and balance check

FL Studio 26.2.1 opened the disposable fixture on the normal KDE Wayland desktop. A separate GTK application using XWayland held focus when the render began. The foreground window belonged to `fl64.exe` after export. Background rendering can take focus on this desktop.

The 3.928-second stereo mix measured −21.8 LUFS. A test reference attenuated by 3 dB produced a −3.0 dB gain recommendation. The fixture’s Master fader started at 0 dB and read back −2.994 dB after applying the recommendation. A fresh FL render measured −24.8 LUFS, matching the reference to the measurement’s 0.1 LU precision. This exercises the existing plan, live edit, render and measurement tools together.

## Completely covered clips in FL 26.2.1

In a disposable arrangement, a 384-tick Pattern 1 starting at tick 96 on track 4 lay completely inside an automation clip. FL’s Select by selected source command selected only the requested pattern instance, ID 7. Deletion removed just that ID. A vertical move changed its lane to 5 at tick 96. A horizontal move returned the same ID to track 4 at tick 48, using an empty lane while dragging. The covering automation and the other clip records matched the baseline. Undo restored each test, with eight history steps for the horizontal move. A second test used two Pattern 1 instances. Shift-clicking the exposed sibling in Select mode removed it from the selection. The checkpoint then contained only the covered ID 7. Deleting and restoring ID 7 preserved the sibling. When two Audio Clips overlapped, deleting one caused FL to change the surviving clip’s fade. The editor now checks for an affected audio neighbour before the gesture.

## Reading an unsaved Playlist edit

In FL 26.2.1, the MIDI session stayed dirty and the named project on disk retained its SHA-256 digest while FL wrote its periodic automatic backup. FL recorded that backup in its Wine registry value `LastSavedBackup`. Comparing the backup to the preceding checkpoint showed ID 7 moving from track 4 to track 5 at tick 96. A second watch through MCP observed FL's independent Undo back to track 4, with no other clip or source changes. The test used the one-minute backup interval in the disposable profile. A watch distinguishes automatic backups from manual-save copies labelled “overwritten.” See [FL’s backup settings](https://www.image-line.com/fl-studio-learning/fl-studio-online-manual/html/envsettings_files.htm).

The unsaved edit tool placed clip ID 13 at track 1, tick 48, moved it to track 2 at tick 48, then deleted it. Each operation was verified against a new FL-authored backup, and the original FLP retained its digest throughout. An earlier delete attempt timed out after a selection change. A fresh backup confirmed the clip was still present before the next attempt.

## Foreground checks on KDE

The direct Wine session still took focus with an FL-specific KWin focus-stealing prevention rule. Setting Wine's `UseTakeFocus` option also allowed the test app to lose focus. Disabling focus acceptance interferes with normal FL interaction. The temporary KWin rule was removed.

For comparison, FL also ran on a private X display with a local Unix-socket viewer. A passive KWin observer recorded the same foreground application throughout a successful render. A separate idle control showed that a newly opened GTK test window could lose focus without any FL action. The private-display test does not establish a fix for the ordinary directly opened Wine session.

A separate test ran Wine’s native Wayland driver on a private KWin desktop. MIDI and window matching worked. FL’s menu bar returned an empty image through PrintWindow, including when cropped from the parent window. BitBlt and WM_PRINTCLIENT also failed to supply readable pixels. Menu recognition stopped the export before sending a command.

## Normal Wine profile on KDE

The normal MIDI service on port 9787 matched FL Studio 26.2.1 with the disposable Focus Fixture project. The installed Effects and Generators entries for Fruity Wrapper had different contents. Requesting the generator through MCP stopped before Browser selection. The project token stayed the same and FL remained clean.

With KDE locked, the matched FL menu capture was entirely black. The tool now reports the locked desktop when it encounters that combination and stops before clicking. A hidden Welcome window also existed, but KWin reported the fixture was on the current desktop and was not minimized. This locked run did not exercise foreground preservation or produce a WAV.

## Background export on the unlocked KDE desktop, 2026-12-12

On KWin 6.8.4 with Wine X11, FL Studio 26.2.1 and the normal controller, a passive KWin observer recorded focus moving to Save, the FL main window, Rendering and back to the main window. Preventing focus only on dialogs still let the main window become active.

With `preserve_kde_focus=true`, the foreground application stayed active throughout a mix export, a split export and a second mix. KWin reported zero opacity for each newly opened FL popup, Save and Rendering window in the window-added callback. The split export produced Insert 12 and Master stems. All three mix WAVs matched the unprotected reference byte for byte, 4.3894 seconds at 48 kHz stereo. An interrupted run with the File menu still open restored its opacity from 0 to 1. KWin subsequently reported that FL accepted input again. The original Window Rules file and the disposable project were unchanged after cleanup.

These observations measure window activation and opacity. They do not measure each displayed frame or eliminate the possibility of a brief flash.

## Locked routing and score rollback, 2026-12-12

In a disposable FL 26.2.1 project, channel 0 was routed to locked insert 1. A request to change its target to 6 without linked routing permission stopped before writing. The channel still targeted 1, FL remained clean and an automatic backup later confirmed the insert lock.

Pattern 1 had notes at ticks 0 and 96. Moving the first to tick 144 and changing its pitch to 71 and velocity to 75 changed the note order. The new score receipt restored the original pitch, velocity and timing. A separate inspection matched every original note field and the complete exported score revision. The named FLP retained its original digest.

## Additional Playlist and recovery checks on 2026-12-12

The following tests ran in disposable FL 26.2.1 projects on a private display.

- Two instances of Pattern 1 were both fully covered by automation on tracks 4 and 5. Selecting the source selected both patterns. Toggling the sibling with its cover and then the cover alone isolated ID 8. Deletion preserved ID 3 and both automation clips. One undo restored the original records.
- In a lane containing two overlapping audio clips, the 478-tick overlap at 96 PPQ and 130 BPM matched both 2,298.077 ms fades. With explicit crossfade removal, deleting ID 8 cleared only the outgoing fade of ID 5. The survivor's other bytes matched. Rollback restored the pair. Creating or moving through an overlap that can recalculate a neighbour's fade remains guarded.
- A one-minute automatic backup interval allowed FL Live to observe group selection, deletion of IDs 3 and 10 and restoration of both by receipt. Other arrangements matched. The named FLP's digest stayed unchanged.
- Inserting Fruity Balance into empty slot 5 on mixer insert 12 advanced the history once. Receipt rollback left the original Fruity Balance in slot 3 and restored the full slot list, mix levels and chain switch. Changing a newly inserted effect's volume from 0.8 to 0.6 left the history count unchanged. Rollback refused the changed parameter. A subsequent slot 7 insertion and rollback passed.

## Kontakt 7 and display scaling on 2026-12-12

FL Studio 26.2.1 opened the English Kontakt 7 VST3 on a private 60 Hz Wine X11 display. The tool identified a 1536 × 960 docked browser at 144 DPI and a 1024 × 640 detached browser at 96 DPI. In the detached case the Load dialog disabled its plugin owner while FL's main window stayed enabled. The native helper checks the dialog owner against the specific editor.

The rack confirmed Oud and Saz. Two notes on the soloed Saz channel produced a 6.63-second stereo 48 kHz WAV with a −9.8 dBFS peak. A separate instrument whose samples referenced an unavailable path raised Content Missing. The tool reported the affected channel and stopped without resubmitting the file or dismissing the warning.
