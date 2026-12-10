# Review and implementation plan

The goal is to edit the open FL Studio project on Wine while leaving the desktop keyboard, pointer and clipboard alone. An isolated FL instance is useful for destructive integration tests. It has no role in serving requests.

1. Keep the existing daemon and device pairing. Two daemons competing for one MIDI device would make targeting ambiguous. Add a separate stdio MCP service with a small controller extension. Keep the old client working. The installed controller lacks the test prefix's arbitrary Python command. Do not install that command on a localhost socket accessible to other local processes.
2. Start with state, global channel addressing, edits, small batches and readback. Lock whole operations across new MCP clients. Pin multi-call operations to the same project generation. Check stale displays on a separate MIDI turn. A timeout after a write has an unknown outcome. Never replay it blindly, restart FL, discard unsaved work or close all editors as routine recovery. Report where to inspect. The old client and humans do not share the lock.
3. Try the documented Browser menu commands before Windows messages. Verify exact preset, destination and resulting slot or channel. Changing a channel's target to load an effect can move a locked insert. Prefer an instrument already routed there. Fuzzy picker results and unchecked menu positions are unsafe.
4. Use FL's save action for explicit saves. Try scoped Wine messages for named exports and automation. Verify results in FL or on disk. A sent message is insufficient. FL itself may raise a modal window. Never fall back to desktop-wide input. A command-line render from disk misses unsaved edits and launches another process, so leave it out of the live path.
5. Separate disk tools by name and result. A file edit cannot update a running project's memory. Use new destinations and validate event layouts. Never silently reload. A snapshot of mixer values cannot roll back arbitrary project changes. Keep rollback limited to verifiable state and leave project versioning under the user's control.
6. Measure audio and calculate suggested gains separately from applying them. Re-render to check interactions with buses and limiting. Keep listening choices and publishing to the A/B player explicit.
7. Test in disposable projects, check both positive and refusal paths, register alongside the existing bridge, and document gaps. A plugin that exposes no meaningful parameters, a changed GUI or an unsupported project format needs a specific diagnostic.

Reference: [Image-Line MIDI scripting manual](https://www.image-line.com/fl-studio-learning/fl-studio-online-manual/html/midi_scripting.htm). The [verification record](verification.md) separates the checks on 25.2.5 and 26.2.1.

## What the prototypes settled

| Original idea | Decision and evidence |
| --- | --- |
| Confirm everything through FL's MIDI menus | Use MIDI for navigation. A second Browser menu selection worked intermittently in the background. Confirm a checked menu row with a message addressed to its FL window. |
| Send Windows messages inside Wine | Adopted. Check the process, owning window and command. Open popup menus on button down. During testing, sending button up too selected Filter under a stationary desktop pointer. |
| Start a render process from the saved project | Omitted. Save As and WAV mix and stem export worked in the open instance with pending edits. |
| Reverse engineer all FLP automation links | Unnecessary for supported live controls. FL creates the link. Import the envelope in its editor and export it again to verify. File builds can reuse existing links. |
| Look for a Save command | FL's MIDI transport Save action worked. It cannot prove the path. Explicit Save As can verify the resulting file. Leave warnings, including trial-plugin lock warnings, to the user. |

## Remaining work toward complete control

1. **Live Playlist editing.** The tested scripting modules expose track controls and time selection. We found no reliable way to enumerate arbitrary live clip instances and read their exact start, duration, source offset and lane. A pointer position alone changes meaning with scroll, snap, zoom, grouping and track height. First establish a read path and compare it with a saved fixture at different zoom levels. Then test one insertion, a move and deletion against before/after clip lists, including overlapping clips and multiple arrangements. Keep exact placements in the explicit file builder until this works.
2. **Broader instrument and note editing.** Support more than adding missing notes, beginning with an inspectable note list and a bounded replacement that preserves per-note properties. Add a verified insert destination for buses without an instrument. Test locked template routing and duplicate preset names. Plugin-specific library browsers need individual adapters where the host exposes no parameter.
3. **Desktop coverage.** Repeat the foreground-app check in the user's normal KDE Wayland session when convenient. Test detached editors, different scaling and translated menus before claiming support. A warning or unreadable menu should still stop the operation.
4. **Recovery and balance.** A verified mix restore covers selected controls. Structural rollback would need a trustworthy edit history and a way to distinguish intervening human edits. Reference matching produces a gain plan. Apply only the chosen changes and measure a fresh render before deciding by ear.
