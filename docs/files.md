# Saved projects and audio files

These tools operate on local files. They use `flpkit` to read FLP data and FFmpeg and FFprobe for audio measurements. They can run with FL Studio closed.

| Tool | Purpose |
| --- | --- |
| `fl_inspect_file` | Read a saved FLP. Choose `summary`, `playlist`, `notes`, `automation`, or `mixer` from `detail`. |
| `fl_check_template` | Report playlist track links, disabled mixer effect chains, mixer inserts locked to channels, audio sample paths, and available automation channels. |
| `fl_build_song_file` | Apply a song spec to a saved FLP and publish a new FLP after disk readback. Supply `source_flp`, `output_flp`, and `spec` as a JSON object or a path to a JSON file. |
| `fl_measure_audio` | Measure integrated LUFS, loudness range, sample peak and true peak. Supply `path` and an optional `window` in seconds. |
| `fl_plan_reference_match` | Measure explicitly paired stems or mixes and calculate gain changes. Supply a list of `pairs` and an optional `ceiling_dbtp` (default −1 dBTP). |
| `fl_prepare_ab_entry` | Return an A/B player entry with playback loudness data for two or more existing renders. |
| `fl_add_ab_entry` | Explicitly prepend an entry to an existing local `tracks.js`. |

## Build a song file

Run `fl_inspect_file` against the source before choosing channel, pattern and arrangement IDs. Use `detail="notes"` with a `pattern` and optional `channel`. Use `detail="playlist"` with an `arrangement` to get that playlist's clip indexes. Use `detail="automation"` with a `channel` to get its curve. Run `fl_check_template` to find template settings that can affect playback.

The output directory must exist and the output FLP path must be new. Pass the inspected `sha256` as `expected_source_sha256` to tie the edit to that exact source revision. The editor stages changes, reads the staged data back, and publishes the completed file under the new name. An empty or no-op spec returns an error.

Example spec for a rack with a generator on channel 0, an audio clip on channel 8 and an existing linked automation clip on channel 12.

```json
{
  "tempo_bpm": 184,
  "notes": [
    {
      "pattern": 53,
      "channel": 0,
      "notes": [
        {"key": 60, "start_beats": 0, "length_beats": 0.25, "velocity": 0.9},
        {"key": 61, "start_beats": 1, "length_beats": 0.25, "velocity": 0.8}
      ]
    }
  ],
  "pattern_names": [{"pattern": 53, "name": "Drum fill"}],
  "sample_paths": [{"channel": 8, "fl_path": "M:\\Demo\\Synth.wav"}],
  "automation": [
    {
      "channel": 12,
      "points": [
        {"position_beats": 0, "value": 0.2},
        {"position_beats": 4, "value": 0.7, "tension": 0.1},
        {"position_beats": 8, "value": 0.4}
      ]
    }
  ],
  "playlists": [
    {
      "arrangement": 0,
      "mode": "replace",
      "tracks": [{"track": 1, "name": "Drums", "unlink": true}],
      "clips": [
        {"kind": "pattern", "pattern": 53, "track": 1, "start_beats": 0, "length_beats": 4},
        {"kind": "audio", "channel": 8, "track": 2, "start_beats": 0, "length_beats": 8},
        {"kind": "automation", "channel": 12, "track": 3, "start_beats": 0, "length_beats": 8}
      ]
    }
  ]
}
```

- Positions count quarter-note beats from zero. A 4/4 bar spans four beats. The file's PPQ determines note and clip position resolution. Channel and arrangement indexes start at zero. Pattern and playlist track numbers start at one.
- Each note operation defaults to `"mode":"replace"` for its specified pattern and channel. Use `"merge"` to add notes and `"notes":[]` with replace to clear a scope. Pitch uses the key number stored in the FLP. Velocity and pan are normalized to 0–1, with pan centered at 0.5.
- A playlist operation defaults to `"mode":"merge"`. It can add clips, remove existing clips by zero-based `remove` indexes, and move clips with `moves` entries containing `index`, `track`, and `start_beats`. Each index comes from the source arrangement's playlist inspection. `"replace"` replaces the arrangement's entire clip list.
- New placements need an existing Playlist event. Check `unsupported_new_clip_arrangements` in `fl_check_template` before building. FL Live reads the clip format from existing placements. If every Playlist is empty, it recognizes files saved by builds 24.2.2.4649, 24.2.99.4720, 25.2.5.5319 and 26.2.1.5875. For other builds, keep a clip placed by FL in the template.
- When adding the first clips to a completely empty project, the builder sets the saved playback switch to Song mode so FL exports the arrangement. Projects with existing placements retain their playback mode.
- New audio and automation placements are uncut with unity clip gain. Existing clip moves carry the original sample window, fades, clip gain and group.
- Sample path edits use the path FL Studio sees, such as a Wine drive path. The destination must already be an audio clip channel with a sample slot. Relative paths depend on the destination directory. FL Studio resolves Wine drives and FL data variables at load time. A sample path change carries the original channel playback and stretch settings.
- Automation edits require an existing linked automation channel. Start at beat zero. Equal positions preserve order for abrupt steps. Values are 0–1 and tension is −1–1. Size playlist placements to the intended curve length. `tempo_bpm` sets the saved tempo and its recognized song-start initialization. An active tempo automation curve can change it during playback. When a project omits the modern tempo field, save it in FL Studio with an explicit tempo before editing it here.
- Renaming a linked playlist track requires `"unlink":true`. Mixer and plugin state are carried through as saved. The tool verifies disk structure and edit readback. Open the new FLP in FL Studio to verify playback, routing and plugin availability.

## Metering and A/B comparisons

An audio window accepts `start_s` and `end_s`. For a reference plan, each pair has `name`, `candidate`, `reference`, and optional `candidate_window` and `reference_window`. Pair corresponding passages in the two renders. The suggested gain is the integrated LUFS difference, capped by the candidate's true peak headroom. It estimates linear gain on the rendered audio. Re-measure after applying any gain or processing in FL. Integrated loudness is unavailable when the measured material is under the EBU R128 gate or shorter than one 400 ms block.

For A/B tests, supply a title and at least two `versions`, each with `label` and a local audio `path`. The two A/B tools measure every version over the same duration, which defaults to the shortest audio file. By default the versions must already be inside the player directory. Pass `served_root` when the web server also serves adjacent files. The entry uses relative paths from the player directory. `fl_prepare_ab_entry` takes `player_directory` and returns the entry for review.

Call `fl_add_ab_entry` with `index_path` when ready to publish. The directory comes from the existing `tracks.js` path. The tool refuses duplicate titles and malformed indexes. Use `expected_index_sha256` when publishing against a reviewed index. The index update checks for changes made during preparation and publishes atomically. Both A/B tools work with existing audio files.

## FL Studio verification

Opened a newly built copy of the stock-plugin rack in FL Studio 25.2.5 build 5319 under the isolated Wine test session. FL read the new pattern and playlist track names. The project held 172 BPM in Song mode after updating the rack's saved tempo initializer. While the clip played, the automated mixer fader read 0.100, 0.245 and 0.433 at ticks 0, 91 and 211. Soloing and rendering the clip tracks separately produced signal from both the FPC note pattern (−16.2 LUFS, −1.6 dBTP) and the audio sample (−25.1 LUFS, −16.2 dBTP).

That playback test exercised the 80-byte playlist format. The 60-byte format was checked by editing a disposable copy of the FL Metal Template and verifying the staged project on disk.

An edited 88-byte project reopened in FL Studio 26.2.1 build 5875 at 172 BPM. FL showed the new pattern, the audio waveform and the rising automation clip on the intended tracks. During Song playback the output meter showed signal and the linked mixer fader read 0.178125 at tick 47 and 0.63125 at tick 338. A second disk test replaced the curve of an automation channel created and saved by FL 26 and verified the new positions, values and tension. A playlist edit on a separate FL 26 factory project preserved all 51 untouched clip records byte for byte.

### First placement in an empty Playlist

Built two placements of a three-note kick pattern from the stock Basic template (24.2.99.4720) through `fl_build_song_file`. In FL Studio 26.2.1, the Pattern mode control exported just one pattern in 2.01 seconds. The generated Song mode file rendered both placements in 6.01 seconds. At 120 BPM the hits crossed −32 dBFS within 0.3 ms of 1, 1.5, 2.5, 4, 4.5 and 5.5 seconds. The WAV matched a control with only the playback switch changed. The other three builds were checked by clearing disposable copies, placing a clip and reading the files back.
