/* Target the Piano Roll header and read FL Live's generated script result. */
#define wmain fl_common_wmain
#include "fl_window.c"
#undef wmain
#include "state_filename.h"

static HWND piano_caption(void) {
    if (!IsWindowEnabled(main_window)) return NULL;
    HWND panel = child(main_window, L"TEventEditForm", L"Piano roll -");
    return child(panel, L"TNewCaption", L"Piano roll -");
}

static BOOL open_piano_menu(unsigned width, unsigned height, unsigned x, unsigned y) {
    HWND caption = piano_caption();
    RECT rect;
    if (!caption || !GetClientRect(caption, &rect) || width != (unsigned)rect.right ||
        height != (unsigned)rect.bottom || x >= width || y >= height || x >= 35) return FALSE;
    /* FL opens the popup on button-down. A second message can activate the
       popup item under the real pointer, whose position this helper leaves alone. */
    return PostMessageW(caption, WM_LBUTTONDOWN, MK_LBUTTON, MAKELPARAM(x, y));
}

static HWND result_form(void) {
    if (IsWindowEnabled(main_window)) return NULL;
    return owned(L"TMsgForm", L"Python message", 0, 1);
}

static HWND result_memo(void) {
    return child(result_form(), L"TQuickMemo", NULL);
}

static BOOL close_result(void) {
    HWND form = result_form();
    return form && PostMessageW(form, WM_CLOSE, 0, 0);
}


int wmain(int argc, wchar_t **argv) {
    count = 0;
    EnumWindows(find_studio, 0);
    if (count != 1 || argc < 4 ||
        wcstoull(argv[2], NULL, 10) != (UINT_PTR)main_window ||
        wcstoul(argv[3], NULL, 10) != studio_pid) {
        fputs("Expected the same verified FL Studio window.\n", stderr);
        return 2;
    }
    const wchar_t *action = argv[1];
    BOOL ok = FALSE;
    if (argc == 4 && !wcscmp(action, L"capture-piano")) {
        ok = capture(piano_caption());
    } else if (argc == 8 && !wcscmp(action, L"piano-menu")) {
        Match match = { L"TQuickPopupMenuWindow", NULL, 0 };
        count = 0;
        EnumWindows(find_owned, (LPARAM)&match);
        if (count == 0)
            ok = open_piano_menu(number(argv[4]), number(argv[5]), number(argv[6]), number(argv[7]));
    } else if (argc == 4 && !wcscmp(action, L"result-present")) {
        printf("%d", !!result_form());
        ok = TRUE;
    } else if (argc == 5 && (!wcscmp(action, L"score-save") || !wcscmp(action, L"score-open"))) {
        ok = state_filename(argv[4], !wcscmp(action,L"score-save"), L".fsc", L"*.fsc");
    } else if (argc == 4 && !wcscmp(action, L"capture-result")) {
        ok = capture(result_memo());
    } else if (argc == 4 && !wcscmp(action, L"close-result")) {
        ok = close_result();
    }
    if (!ok) {
        fputs("Expected one Piano Roll in the verified FL Studio window.\n", stderr);
        return 1;
    }
    return 0;
}
