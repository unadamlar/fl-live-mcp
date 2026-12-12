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

The original implementation shared a daemon with the old bridge. FL Live now owns the ALSA ports through `fl-live-midi.service` and bundles the existing FL controller base. Codex, Claude and Hermes use the same stdio server and live-operation lock.

| Original idea | Decision and evidence |
| --- | --- |
| Confirm everything through FL's MIDI menus | Use MIDI for navigation. A second Browser menu selection worked intermittently in the background. Confirm a checked menu row with a message addressed to its FL window. |
| Send Windows messages inside Wine | Adopted. Check the process, owning window and command. Open popup menus on button down. During testing, sending button up too selected Filter under a stationary desktop pointer. |
| Start a render process from the saved project | Omitted. Save As and WAV mix and stem export worked in the open instance with pending edits. |
| Reverse engineer all FLP automation links | Unnecessary for supported live controls. FL creates the link. Import the envelope in its editor and export it again to verify. File builds can reuse existing links. |
| Look for a Save command | FL's MIDI transport Save action worked. It cannot prove the path. Explicit Save As can verify the resulting file. Leave warnings, including trial-plugin lock warnings, to the user. |

## Roadmap verification on FL Studio 26.2.1

The [integration record](verification.md) describes the project fixtures and the checks behind these results.

| Capability | Verified scope | Where the tool stops |
| --- | --- | --- |
| Playlist editing | Place, move and delete pattern, audio and automation instances. Move or delete whole groups. Address stacked clips by ID and isolate covered siblings with selection toggles. | Requires a focused, docked Playlist with addressable positions. Refuse ambiguous selections. Removing an automatic crossfade is opt-in and limited to a verified two-clip pair. |
| Unsaved editing | Compare successive FL automatic backups without writing the open FLP. Verify individual changes, group deletion and receipt-based rollback. | A named project and fresh backups are required. An expired watch or missing backup cannot prove an edit succeeded. |
| Notes and instruments | Inspect and replace bounded notes. Verify insert and slot identities, refuse ambiguous presets and protect linked routing. Load a local instrument into a new Kontakt 7 channel. | English menus and recognized layouts. Other plugins can require their own adapters. |
| Desktop | Preserve foreground focus on KWin 6.8 with Wine X11 during background mix and stem renders. Verify docked and detached Kontakt at two scales. | Optional export guard. A locked desktop, unreadable menu or unexpected dialog needs attention. Native Wine Wayland menu capture was unreadable. |
| Recovery | Verify mix restore and one-use rollback receipts for Playlist edits, note replacement and a Fruity Balance slot insertion. | These receipts cover specific operations. They cannot restore arbitrary plugin state or roll back unrelated work. |
| Balance | Apply a gain plan and measure a fresh render against the target. | The controlled −3 dB test checks level changes. Listening decisions remain with the user. |
