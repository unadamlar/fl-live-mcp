# FL Studio window operations on Wine

`fl_save_as(path)` saves the open project to a new `.flp`. `fl_render_wav(path, split_tracks=True)` exports the full arrangement as a WAV mix and a second pass of FL's split mixer tracks. Both tools take an absolute path in an existing directory. The mix pass uses the current FL export quality, bit depth, sample rate, tail, and effect options. The render tool changes the mode and split setting only as needed and attempts to restore Pattern transport mode after a successful render. FL remembers the split setting from the last pass.

## Setup

Build the Windows helper with `make -C native`. The helper requires Wine and a 64-bit MinGW C compiler. OCR requires Tesseract with English language data. Use the system language data or place `eng.traineddata` under `~/.local/share/tessdata`, or set `TESSDATA_PREFIX` explicitly.

Run the server with the same Wine prefix and display environment as the open FL Studio. The helper uses `FL_LIVE_WINEPREFIX`, then `WINEPREFIX`, then `~/.wine`. Set `FL_LIVE_WINE` if FL uses a Wine executable other than `wine`. The selected prefix must map its `Z:` drive to `/`. The window controls were tested with FL Studio Producer Edition 2025 version 25.2.5 build 5319 and 2026 version 26.2.1 build 5875, using the English interface under Wine/X11. Controls with altered names or unrecognized highlighting stop the operation. Wine can clip a captured control when another window covers it. An uncovered FL window may remain in the background when a different app has focus.

## Scope and verification

- The helper locates a unique FL Studio main window using its class, caption, process and prefix. It binds subsequent commands to that window and process. Menu commands open the popup with a scoped button press, read its labels and selection, then confirm with Return. Save As sets the filename in FL's owned file dialog and verifies the output's FLP header and declared data length.
- The render tool checks the project and stopped transport before each pass. It verifies the output file type, matching render dialog, full-song mode and split mixer option. FL's local dialog must have upload and show-files options off. The tool waits for FL to return to its main window, checks the WAV headers and publishes complete files using exclusive creation. A failed render retains staged files at the path reported in the error. An owned error or warning dialog stops the wait promptly and stays open for inspection. This includes FL Studio 2026 trial-plugin save warnings. A split pass can include FL's Master and Current files as well as dedicated mixer inserts. The separate mix pass provides the ordinary mix export.
- The helper posts messages to individual FL windows and reads their client areas. The file dialog receives its path through its own text control. All work runs in the existing FL instance.

## Isolated verification

The test FL ran on Xvnc `:160` using `~/.wine-fltest` and a scratch copy of Baroque Inferno. A live tempo edit from 175 to 178 BPM was saved to a new FLP. A WAV export produced a 77.005-second, stereo, 48 kHz, 32-bit float mix. A split export produced 35 mixer WAVs. The mix and drum-bus files both contained audio signal. The separate focus test kept a GTK app active before and after the Save As and through both render passes. Covering the File label with the GTK window caused the operation to stop before posting a menu action. Verification used the isolated X11 display.

A separate 2026 test used a stock drum arrangement. Save As preserved a live tempo edit from 120 to 124 BPM. The full-song export produced a 3.876-second, 48 kHz, stereo 16-bit mix and four split WAVs including Master. The mix and three drum inserts contained signal. A second export confirmed that FL returned to Pattern mode and the separate GTK app retained focus. Save As also passed with the pointer inside the popup area, and the previous project file retained the same contents.


## KDE background export

With one FL Studio instance using Wine X11 on a KWin 6.8 Wayland desktop, keep another application active and request `preserve_kde_focus=true`. This is optional on `fl_render_wav` and `fl_save_as`. The live desktop test covered ordinary and split WAV exports. The guard requires `qdbus6`, `xprop` and a writable, regular KWin rules file or a writable configuration directory. Leave the desktop unlocked and the FL menu bar readable. An explicit request on an unsupported desktop or with FL already active stops before opening File.

For the duration of the request a separate process inserts a rule preventing fl64.exe windows from accepting focus. It loads `fl_live/kde_dialogs.js` through KWin. The script sets the opacity of newly opened FL popups, Save and Rendering windows to zero. It leaves the main window, existing editors and managed warning dialogs alone. The export still uses FL’s normal interface. Avoid interacting with FL during the job. The setting does not block mouse input or guarantee that a compositor never displays a frame.

The worker restores KWin configuration and unloads the script when its pipe closes, including if the MCP process exits. Existing configuration bytes are restored when no other changes occur. If settings change concurrently, the worker removes only its rule. A crash of the guard itself or power loss can require removal of **FL Live transient focus guard** in System Settings → Window Rules. Check any remaining FL dialog before retrying an interrupted operation.
