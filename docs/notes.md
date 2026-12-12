# Live Piano Roll notes

`fl_ensure_piano_notes` writes chords and other overlapping notes in the
selected pattern of the current FL Studio project. Pass the global Channel
Rack index and the one-based pattern index. Get both from the live project
tools. Stop playback, select the pattern and allow the job to finish before
using FL's menus.

Each of up to 512 notes takes MIDI `pitch` (0–127, with FL C5 = 60), starting
`tick`, positive `duration` in ticks and MIDI `velocity` (1–127, default 100).
Read the project's ticks per quarter note (`ppq`) from `live_state`. For
example, at 48 PPQ a quarter-note C-major chord from the start of the pattern
uses pitches 60, 64 and 67, each with `tick: 0` and `duration: 48`.

The tool preserves existing notes. A note that already has the requested
pitch, tick, duration and velocity counts toward the request. Repeat an
identical note in the input if that position needs multiple copies. A retry
of the same request adds nothing once all requested notes are present.

FL's MIDI scripting opens the exact global channel's Piano Roll. The helper
checks the target and invokes a generated, named Piano Roll script using
messages scoped to FL windows. The script compares the before and after
note contents in FL, including pitch, timing, duration and velocity, then
reports the counts through a job-identified FL dialog. The tool closes the
verified report and deletes the temporary script. FL can evaluate the script
twice, so each evaluation adds only missing notes. No project save is
triggered. The generated job may occupy FL's last-run script menu entry
until another script runs.

This path is verified in FL Studio 25.2.5 (build 5319) and 26.2.1 (build 5875)
on Wine with the English, docked Piano Roll and the default popup theme. It
relies on the Win32 helper and Tesseract recognizing the menu and report.
FL must recognize an instrument, sampler or layer on the specified channel.
When the target instrument is hidden by a Channel Rack filter, opening its
Piano Roll can change the filter to reveal it. The tool supports patterns up to 10,000
existing notes and note end positions up to 1,000,000 ticks. It does not expose
arbitrary note deletion. If confirmation fails after invocation, inspect the Piano Roll
before continuing. For the available score fields, see the
[Image-Line Piano Roll scripting reference](https://www.image-line.com/fl-studio-learning/fl-studio-online-manual/html/pianoroll_scripting_api.htm).

## Inspect and replace existing notes

On FL Studio 26.2.1, call `fl_inspect_piano_notes` with the global channel index and one-based pattern index. The editor exports its current score to a temporary FSC file. The result includes a revision, indexed raw note properties and a continuation offset for scores larger than one page. The project stays open with its pending edits.

Pass the returned project token and revision, the same channel and pattern, and an `edits` list to `fl_replace_piano_notes`. For example, `[{"index":0,"pitch":71,"tick":144,"velocity":80}]` changes three properties on one note. Each entry must address a distinct existing index. Velocity in this tool is the raw score byte in the supported range 1–127. The tool checks the original revision before importing and re-exports the score to compare all notes and other score data. FL can reorder notes after a timing change. Inspect again before using indices for a subsequent edit or after a failure.


A verified replacement can return an `undo_receipt`. Call `fl_rollback_piano_notes` with that receipt and the same project token. It checks FL’s undo history and the current exported score, then reimports only the inverse note changes and verifies the result. A successful rollback consumes the receipt. The latest receipt per MIDI port stores the original values of changed fields in the user runtime directory. A receipt cannot undo note insertion. An original value outside the replacement limits can prevent generation of a receipt.
