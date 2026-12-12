/* Reuse the same process, ownership, dialog and bounded messaging checks. */
#define wmain fl_common_main
#include "fl_window.c"
#undef wmain
#include "state_filename.h"

static HWND toolbar;
static unsigned bars;
static BOOL CALLBACK find_bar(HWND w, LPARAM parent) {
    RECT r;
    if (GetParent(w)==(HWND)parent && available(w) && has_class(w,L"TWPControl") &&
        GetClientRect(w,&r) && r.right>200 && r.bottom>=15 && r.bottom<=70) {
        toolbar=w;
        bars++;
    }
    return TRUE;
}

static BOOL menu(const wchar_t *title) {
    if (!IsWindowEnabled(main_window)) return FALSE;
    HWND form=child(main_window,L"TPluginForm",title);
    HWND panel=child(form,L"TVectorPanel",L"Automation editor");
    HWND env=child(panel,L"TMEnvEditor",NULL);
    if (!env) return FALSE;
    EnumChildWindows(env,find_bar,(LPARAM)env);
    RECT r;
    if (bars!=1 || !GetClientRect(toolbar,&r)) return FALSE;
    /* FL opens on press. A release can activate the command under the
       physical pointer before we have verified any menu text. */
    return PostMessageW(toolbar, WM_LBUTTONDOWN, MK_LBUTTON,
                        MAKELPARAM(r.bottom/3, r.bottom/2));
}

int wmain(int argc,wchar_t **argv) {
    SetProcessDPIAware();
    if (argc!=5) return 1;
    EnumWindows(find_studio,0);
    if (count!=1 || wcstoull(argv[2],NULL,10)!=(UINT_PTR)main_window || number(argv[3])!=studio_pid)
        return 2;
    BOOL ok=FALSE;
    if (!wcscmp(argv[1],L"menu")) ok=menu(argv[4]);
    else if (!wcscmp(argv[1],L"save") || !wcscmp(argv[1],L"open"))
        ok=state_filename(argv[4],!wcscmp(argv[1],L"save"),L".fnv",L"*.fnv");
    return ok?0:3;
}
