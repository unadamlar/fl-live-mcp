# Live project editing

The tools operate on the project open in FL Studio. Read `live_state` for the
project token and pass it to subsequent edits when a read and write span
several tool calls. The token changes after a project load, including a reload
of the same file. A tool call verifies its write by reading from FL again.

Mixer and global Channel Rack indices start at zero. Mixer 0 is Master, and
the special Current utility track is excluded. Effect slots are 0–9 in the API
and 1–10 in FL's mixer. Use slot `-1` for a generator on a global channel.
Playlist tracks and patterns start at one. Use the returned `next_start` to
continue a page, including empty pages with remaining indices. FL can report
a pattern count of 1 in a project containing pattern 99. Use the indices
returned by `live_list`. It includes populated patterns and the current one.
New patterns are appended after the highest of those indices.

Global addressing still leaves one UI constraint. FL cannot reliably select a
hidden instrument. Use `fl_show_all_channels` before selecting one. Effect
insertion and generator automation do this automatically. If filtered, the
tool focuses the docked rack and sends [Page Up to the rack](https://www.image-line.com/fl-studio-learning/fl-studio-online-manual/html/channelrack.htm)
until the visible count matches the global count. It leaves the group visible.

| Tools | Scope |
| --- | --- |
| `live_state`, `live_transport` | Read tempo, transport and project state. Play, stop, switch between Song and Pattern, seek in ticks, set BPM or close FL windows. |
| `live_list`, `live_get` | Read mixer, channel, playlist, pattern or marker names and supported properties. |
| `live_effects`, `live_params`, `live_parameter` | Read effect slots, named parameter pages, and individual normalized values and display strings. |
| `live_set_parameter` | Set a normalized parameter or solve for a displayed value. |
| `live_routes` | List active mixer sends and normalized send levels. |
| `live_preflight` | Find populated mixer inserts with effect slots bypassed and report template behavior. |
| `live_edit`, `live_batch` | Apply one mixer, channel, playlist or pattern edit, or a batch of up to 24 edits. |
| `live_new_pattern`, `live_add_marker` | Append and select a fresh pattern, or add a marker at an absolute tick greater than zero. Marker verification observes the name count because FL exposes marker names only. |
| `live_steps`, `live_set_steps`, `live_set_step_notes` | Read or set sequencer steps and edit active step pitch and velocity in the selected pattern. |

## Edit fields

Each edit has an `action` and an `index`. Send an additional `value` as shown
below. Select and mute actions act on FL's live selection and state.

| Actions | Value and additional fields |
| --- | --- |
| `mixer_db`, `channel_db` | Fader position in dB, solved against FL's own readback. FL's available range depends on the control. Playback must be stopped for a dB search. |
| `mixer_normalized`, `channel_normalized` | Fader position from 0 to 1. A silent fader reads back with `db: null`. |
| `mixer_pan`, `channel_pan`, `mixer_stereo` | From -1 to 1. |
| `mixer_mute`, `mixer_solo`, `mixer_fx`, `channel_mute`, `channel_solo`, `playlist_mute` | Boolean state. `mixer_fx` controls the entire insert's FX switch. |
| `mixer_slot_mix` | Slot mix from 0 to 1, plus `slot`. |
| `mixer_name`, `channel_name`, `playlist_name`, `pattern_name` | New name. Set `allow_linked: true` for playlist renames after checking linked tracks. A name change can propagate to linked tracks. |
| `mixer_select`, `channel_select`, `pattern_select` | Index only. |
| `channel_route` | Destination insert index. Set `allow_linked: true` after checking the channel link. A locked channel can move its old insert and effects. |
| `mixer_route` | Boolean state, plus `destination`. For an enabled send, optionally use `level` from 0 to 1. |

Batch preflight checks the indexed targets and requested values before writing.
A batch reports each verified edit, the first failure if any, and whether the
last edit needs inspection. Earlier verified edits are kept. If an insert
name changes while retargeting a channel, the batch stops for inspection.

## Displayed values

Use an exact label such as `Low pass` or a number and units such as `-6 dB`,
`9 kHz`, `320 ms`, `50%` or `2:1`. When several parameters share a name,
use the parameter index. Large plugins can require multiple pages to locate
their parameter names. The display solver probes the requested control with
transport stopped, searches a bounded set of points, and checks the value FL
displays. Use `tolerance` in the requested units to accept plugin rounding.
For instance `0.1` with `3.2 s` permits 3.1–3.3 s. Normalized writes verify
within 0.00015 by default and can use a larger tolerance for quantized controls.

If a search fails, the result records whether the original value was
confirmed restored. FL may withhold display strings, quantize normalized
values, or reapply a linked value. Inspect a failed or uncertain readback
before making another change. Exact labels are searched at 1/32 increments,
so some narrow ranges may need an explicit normalized position.

## Step sequencer

The Channel Rack channel index and step index are both zero-based. Select
the destination pattern first, then pass its one-based index to each write.
`live_set_steps` takes up to 16 Boolean states. `live_set_step_notes` takes
up to eight consecutive active steps with `pitch` (0–127, FL C5 = 60) and/or
`velocity` (1–127). Read notes with `include_notes: true` and `count` up to
eight. The tools address the first 512 steps of a pattern. On FL 25.2.5 a
write can extend the pattern in increments of one bar. Step indices refer
to the step sequencer grid.

The FL-specific calls and index conventions are from the
[Image-Line MIDI scripting reference](https://www.image-line.com/fl-studio-learning/fl-studio-online-manual/html/midi_scripting.htm).
