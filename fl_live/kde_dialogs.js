// Only affect newly mapped FL export windows. Never change the main window,
// existing editors, or a warning that needs the user's attention.
const hosts = workspace.windowList().filter(w =>
    w.resourceClass === "fl64.exe" && w.normalWindow && / - FL Studio 20(25|26)$/.test(w.caption)
);
if (hosts.length !== 1 || hosts[0].wantsInput) {
    throw new Error("FL Live could not verify the protected FL window");
}
const pid = hosts[0].pid;
const hidden = new Map();
function onAdded(w) {
    if (w.resourceClass !== "fl64.exe" || w.pid !== pid || !w.dialog) return;
    if (w.managed && w.caption !== "Save" && !w.caption.startsWith("Rendering to ")) return;
    hidden.set(w, [w.opacity, w.keepBelow, w.skipTaskbar]);
    w.opacity = 0;
    if (w.managed) {
        w.keepBelow = true;
        w.skipTaskbar = true;
    }
}
workspace.windowAdded.connect(onAdded);
workspace.windowRemoved.connect(w => hidden.delete(w));
// The focus worker reloads the original rules before unloading this script.
// Restore any live menu or dialog left open by a failure or cancellation.
options.configChanged.connect(() => {
    workspace.windowAdded.disconnect(onAdded);
    hidden.forEach((previous, w) => {
        if (w.deleted) return;
        w.opacity = previous[0];
        if (w.managed) {
            w.keepBelow = previous[1];
            w.skipTaskbar = previous[2];
        }
    });
    hidden.clear();
});
