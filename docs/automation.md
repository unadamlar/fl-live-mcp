# Live automation

The server asks FL to create the target link, then edits the envelope in that same open project. No project save or reload is involved. FL may open menus, a plugin editor, the Channel Settings window and native file dialogs. Leave these controls visible and untouched while the call runs.

1. Read `fl_time_selection`. Set the intended region in absolute ticks with `action="set"`, or use `action="clear"` for FL's normal full-song behavior. The result gives ticks per beat. The selection persists.
2. Use `fl_create_automation` for a named plugin parameter or `fl_automate_mixer` for a fader, pan or tempo. The server nudges the control, restores it, reads the Last tweaked caption, checks the selected command, then verifies a new automation channel with the same name. Avoid controls that trigger actions when touched. FL can abbreviate the title. A mismatch stops the command. Inspect the menu, dismiss it and use the exact expected caption only if it identifies the intended control.
3. Use `fl_read_curve` with that global channel number. FL exports a temporary .fnv envelope. The returned positions are quarter-note beats from the clip start. Raw flags describe FL segment types.
4. Use `fl_set_curve` with that channel and exact name. It replaces the whole shared envelope, including any special segment shapes, with ordinary single-curve segments. A tension of zero makes a straight segment. Tension belongs to the point ending a segment. All placements using this automation channel share the changes. Match the end beat to the intended clip length. Playlist placement and cropping are separate.

Example arguments for a four-beat envelope follow. Use the actual channel and name from FL.

```json
{
  "channel": 54,
  "expected_name": "Balance (Slot 3) - Kick 1 - Volume",
  "points": [
    {"position_beats": 0, "value": 0.4},
    {"position_beats": 1.5, "value": 0.95, "tension": -0.3},
    {"position_beats": 4, "value": 0.5}
  ]
}
```

FL Live checks the envelope format, retains the surrounding state bytes, imports the new envelope into the uniquely named editor, then exports it again and compares positions, values and tension. Temporary state files are removed. A failed verification can leave an applied edit. Read the curve before retrying. The editor must be docked inside FL, with its normal English menu layout and Z: mapped to the Linux filesystem root.
