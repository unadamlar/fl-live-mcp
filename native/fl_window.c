/* Narrow Win32 interface for FL Studio 2025 and 2026. All messages go to verified FL HWNDs. */
#include <windows.h>
#include <fcntl.h>
#include <io.h>
#include <stdio.h>
#include <wchar.h>

#define COUNT_OF(a) (sizeof(a) / sizeof((a)[0]))
#define CAPTION_MAX 2048

static HWND main_window;
static DWORD studio_pid;
static HWND first_window;
static unsigned count;

static BOOL has_class(HWND window, const wchar_t *expected) {
    wchar_t name[128];
    return GetClassNameW(window, name, COUNT_OF(name)) && !wcscmp(name, expected);
}

static BOOL has_title(HWND window, const wchar_t *expected) {
    wchar_t title[CAPTION_MAX];
    return GetWindowTextW(window, title, COUNT_OF(title)) && !wcscmp(title, expected);
}

static BOOL is_fl_process(DWORD pid) {
    HANDLE process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
    if (!process) return FALSE;
    wchar_t path[4096];
    DWORD length = COUNT_OF(path);
    BOOL got_path = QueryFullProcessImageNameW(process, 0, path, &length);
    CloseHandle(process);
    if (!got_path) return FALSE;
    wchar_t *basename = wcsrchr(path, L'\\');
    return basename && !_wcsicmp(basename + 1, L"FL64.exe");
}

static BOOL CALLBACK find_studio(HWND window, LPARAM ignored) {
    (void)ignored;
    DWORD pid;
    GetWindowThreadProcessId(window, &pid);
    wchar_t title[CAPTION_MAX];
    if (IsWindowVisible(window) && has_class(window, L"TFruityLoopsMainForm") &&
        GetWindowTextW(window, title, COUNT_OF(title)) &&
        (wcsstr(title, L"FL Studio 2025") || wcsstr(title, L"FL Studio 2026")) &&
        is_fl_process(pid)) {
        main_window = window;
        studio_pid = pid;
        count++;
    }
    return TRUE;
}

static BOOL available(HWND window) {
    DWORD pid;
    return GetWindowThreadProcessId(window, &pid) && pid == studio_pid &&
        IsWindowVisible(window) && IsWindowEnabled(window);
}

static BOOL owned_by_main(HWND window) {
    for (unsigned i = 0; i < 10 && window; i++) {
        window = GetWindow(window, GW_OWNER);
        if (window == main_window) return TRUE;
    }
    return FALSE;
}

typedef struct {
    const wchar_t *class_name;
    const wchar_t *caption;
    unsigned selected;
} Match;

static BOOL matches(HWND window, const Match *match) {
    return available(window) && has_class(window, match->class_name) &&
        (!match->caption || has_title(window, match->caption));
}

static BOOL CALLBACK find_owned(HWND window, LPARAM data) {
    Match *match = (Match *)data;
    if (owned_by_main(window) && matches(window, match)) {
        if (count == match->selected) first_window = window;
        count++;
    }
    return TRUE;
}

static BOOL CALLBACK find_child(HWND window, LPARAM data) {
    Match *match = (Match *)data;
    if (matches(window, match)) {
        first_window = window;
        count++;
    }
    return TRUE;
}

static HWND owned(const wchar_t *class_name, const wchar_t *caption, unsigned selected,
                  unsigned expected_count) {
    Match match = { class_name, caption, selected };
    first_window = NULL;
    count = 0;
    EnumWindows(find_owned, (LPARAM)&match);
    return count == expected_count ? first_window : NULL;
}

static HWND child(HWND parent, const wchar_t *class_name, const wchar_t *caption) {
    if (!parent) return NULL;
    Match match = { class_name, caption, 0 };
    first_window = NULL;
    count = 0;
    EnumChildWindows(parent, find_child, (LPARAM)&match);
    return count == 1 ? first_window : NULL;
}

static HWND popup(unsigned selected, unsigned expected_count) {
    if (!IsWindowEnabled(main_window) || expected_count < 1 || expected_count > 4 ||
        selected >= expected_count) return NULL;
    return owned(L"TQuickPopupMenuWindow", NULL, selected, expected_count);
}

static HWND menu_bar(void) {
    if (!IsWindowVisible(main_window) || !IsWindowEnabled(main_window)) return NULL;
    Match match = { L"TQuickPopupMenuWindow", NULL, 0 };
    count = 0;
    EnumWindows(find_owned, (LPARAM)&match);
    return count == 0 ? child(main_window, L"TNewMenu", NULL) : NULL;
}

static BOOL send_to_window(HWND window, UINT message, WPARAM wparam, LPARAM lparam, DWORD_PTR *result) {
    return !!SendMessageTimeoutW(window, message, wparam, lparam,
        SMTO_BLOCK | SMTO_ABORTIFHUNG, 1500, result);
}

static BOOL utf8(FILE *out, const wchar_t *text) {
    char buffer[CAPTION_MAX * 4];
    int length = WideCharToMultiByte(CP_UTF8, 0, text, -1, buffer, sizeof(buffer), NULL, NULL);
    if (!length) return FALSE;
    return fwrite(buffer, 1, length - 1, out) == (size_t)length - 1;
}

/* FL 2025 and 2026 use different VCL classes for their warnings and errors. */
static BOOL CALLBACK find_blocking_dialog(HWND window, LPARAM ignored) {
    (void)ignored;
    if (!available(window) || !owned_by_main(window)) return TRUE;
    if (has_class(window, L"TMsgForm") || has_class(window, L"TFLMsgForm") ||
        (has_class(window, L"#32770") && !has_title(window, L"Save"))) {
        first_window = window;
        return FALSE;
    }
    return TRUE;
}

static BOOL report_blocking_dialog(void) {
    first_window = NULL;
    EnumWindows(find_blocking_dialog, 0);
    if (!first_window) return FALSE;
    wchar_t title[CAPTION_MAX];
    fputs("FL Studio opened a dialog that needs attention", stderr);
    if (GetWindowTextW(first_window, title, COUNT_OF(title))) {
        fputs(" (", stderr);
        utf8(stderr, title);
        fputc(')', stderr);
    }
    fputs(". Inspect it in FL Studio before retrying.\n", stderr);
    return TRUE;
}

static BOOL capture(HWND window) {
    RECT rect;
    if (!window || !GetClientRect(window, &rect) || rect.right < 10 || rect.bottom < 10 ||
        rect.right > 5000 || rect.bottom > 5000) return FALSE;
    BITMAPINFO info = {0};
    BITMAPINFOHEADER *header = &info.bmiHeader;
    unsigned int bytes = rect.right * rect.bottom * 4;
    header->biSize = sizeof(*header);
    header->biWidth = rect.right;
    header->biHeight = -rect.bottom;
    header->biPlanes = 1;
    header->biBitCount = 32;
    header->biCompression = BI_RGB;
    header->biSizeImage = bytes;
    HDC dc = CreateCompatibleDC(NULL);
    if (!dc) return FALSE;
    void *pixels = NULL;
    HBITMAP image = CreateDIBSection(dc, &info, DIB_RGB_COLORS, &pixels, NULL, 0);
    if (!image) {
        DeleteDC(dc);
        return FALSE;
    }
    HGDIOBJ old = SelectObject(dc, image);
    BOOL ok = old && PrintWindow(window, dc, PW_CLIENTONLY);
    if (ok) {
        BITMAPFILEHEADER file = {0};
        file.bfType = 0x4D42;
        file.bfOffBits = sizeof(file) + sizeof(*header);
        file.bfSize = file.bfOffBits + bytes;
        _setmode(_fileno(stdout), _O_BINARY);
        ok = fwrite(&file, sizeof(file), 1, stdout) &&
            fwrite(header, sizeof(*header), 1, stdout) && fwrite(pixels, 1, bytes, stdout) == bytes;
    }
    if (old) SelectObject(dc, old);
    DeleteObject(image);
    DeleteDC(dc);
    return ok;
}

static BOOL press(HWND window, unsigned key, unsigned repeat) {
    if (!window || repeat < 1 || repeat > 15) return FALSE;
    switch (key) {
        case VK_PRIOR: case VK_RETURN: case VK_ESCAPE: case VK_DOWN: case VK_RIGHT: case VK_UP: break;
        default: return FALSE;
    }
    unsigned scan = MapVirtualKeyW(key, MAPVK_VK_TO_VSC_EX);
    LPARAM flags = 1 | ((scan & 255) << 16) | ((scan >> 8) ? (1U << 24) : 0);
    for (unsigned i = 0; i < repeat; i++) {
        if (!PostMessageW(window, WM_KEYDOWN, key, flags) ||
            !PostMessageW(window, WM_KEYUP, key, flags | (LPARAM)0xc0000000U)) return FALSE;
    }
    return TRUE;
}

static BOOL mouse_down(HWND window, unsigned width, unsigned height, unsigned x, unsigned y) {
    RECT rect;
    if (!window || !GetClientRect(window, &rect) || width != (unsigned)rect.right ||
        height != (unsigned)rect.bottom || x >= width || y >= height) return FALSE;
    return PostMessageW(window, WM_LBUTTONDOWN, MK_LBUTTON, MAKELPARAM(x, y));
}

static BOOL click(HWND window, unsigned width, unsigned height, unsigned x, unsigned y) {
    return mouse_down(window, width, height, x, y) &&
        PostMessageW(window, WM_LBUTTONUP, 0, MAKELPARAM(x, y));
}

static HWND save_dialog(void) {
    if (IsWindowEnabled(main_window)) return NULL;
    return owned(L"#32770", L"Save", 0, 1);
}

static BOOL save_filename(const wchar_t *path, const wchar_t *kind) {
    HWND dialog = save_dialog();
    if (!dialog) return FALSE;
    const wchar_t *extension = wcsrchr(path, L'.');
    const wchar_t *expected = !wcscmp(kind, L"flp") ? L".flp" :
        !wcscmp(kind, L"wav") ? L".wav" : NULL;
    if (!extension || !expected || _wcsicmp(extension, expected) ||
        wcslen(path) >= CAPTION_MAX || path[1] != L':' || path[2] != L'\\') return FALSE;
    HWND edit = GetDlgItem(dialog, 1152);
    HWND format = GetDlgItem(dialog, 1136);
    HWND button = GetDlgItem(dialog, IDOK);
    if (!available(edit) || !has_class(edit, L"Edit") || !available(format) ||
        !has_class(format, L"ComboBox") || !available(button) || !has_class(button, L"Button") ||
        !has_title(button, L"Save")) return FALSE;
    DWORD_PTR index, size, result;
    wchar_t description[CAPTION_MAX] = {0};
    if (!send_to_window(format, CB_GETCURSEL, 0, 0, &index) || index == (DWORD_PTR)CB_ERR ||
        !send_to_window(format, CB_GETLBTEXTLEN, index, 0, &size) || size >= COUNT_OF(description) ||
        !send_to_window(format, CB_GETLBTEXT, index, (LPARAM)description, &result)) return FALSE;
    if (!wcsstr(description, !wcscmp(kind, L"wav") ? L"*.wav" : L"*.flp")) {
        fputs("Save dialog offered an unexpected file type.\n", stderr);
        return FALSE;
    }
    wchar_t actual[CAPTION_MAX] = {0};
    return send_to_window(edit, WM_SETTEXT, 0, (LPARAM)path, &result) && result &&
        send_to_window(edit, WM_GETTEXT, COUNT_OF(actual), (LPARAM)actual, &result) && !wcscmp(path, actual) &&
        PostMessageW(button, BM_CLICK, 0, 0);
}

static HWND render_form(const wchar_t *filename) {
    HWND form = owned(L"TWAVRenderForm", NULL, 0, 1);
    wchar_t title[CAPTION_MAX];
    const wchar_t prefix[] = L"Rendering to ";
    if (!form || IsWindowEnabled(main_window) ||
        !GetWindowTextW(form, title, COUNT_OF(title)) ||
        wcsncmp(title, prefix, COUNT_OF(prefix) - 1)) return NULL;
    const wchar_t *name = title + COUNT_OF(prefix) - 1;
    while (*name == L' ' || (*name >= 0xe000 && *name <= 0xf8ff)) name++;
    return !_wcsicmp(name, filename) ? form : NULL;
}

static HWND render_panel(const wchar_t *filename, const wchar_t *panel) {
    if (wcscmp(panel, L"Project type") && wcscmp(panel, L"Miscellaneous") &&
        wcscmp(panel, L"Output format") && wcscmp(panel, L"Upload to 3rd party service")) return NULL;
    return child(render_form(filename), L"TVectorPanel", panel);
}

static unsigned number(const wchar_t *value) {
    return wcstoul(value, NULL, 10);
}

int wmain(int argc, wchar_t **argv) {
    SetProcessDPIAware();
    if (argc < 2) return 1;
    const wchar_t *action = argv[1];
    wchar_t title[CAPTION_MAX];
    if (argc == 2 && !wcscmp(action, L"session")) {
        EnumWindows(find_studio, 0);
        if (count != 1) {
            fputs("Expected one visible FL Studio 2025 or 2026 main window in this Wine prefix.\n", stderr);
            return 2;
        }
        printf("%llu\t%lu\t", (unsigned long long)(UINT_PTR)main_window, studio_pid);
        GetWindowTextW(main_window, title, COUNT_OF(title));
        return utf8(stdout, title) ? 0 : 1;
    }
    if (argc < 4) return 1;
    main_window = (HWND)(UINT_PTR)wcstoull(argv[2], NULL, 10);
    if (!GetWindowThreadProcessId(main_window, &studio_pid) || number(argv[3]) != studio_pid ||
        !has_class(main_window, L"TFruityLoopsMainForm") || !is_fl_process(studio_pid)) {
        fputs("FL Studio window changed during the operation.\n", stderr);
        return 2;
    }
    if ((!wcscmp(action, L"studio-ready") || !wcscmp(action, L"wait-save") ||
         !wcscmp(action, L"wait-render")) && report_blocking_dialog()) return 3;
    BOOL ok = FALSE;
    if (argc == 4 && !wcscmp(action, L"popup-count")) {
        Match match = { L"TQuickPopupMenuWindow", NULL, 0 };
        count = 0;
        EnumWindows(find_owned, (LPARAM)&match);
        printf("%u", count);
        ok = TRUE;
    } else if (argc == 4 && !wcscmp(action, L"rack-previous-group")) {
        HWND rack = menu_bar() ? child(main_window, L"TStepSeqForm", L"Channel rack") : NULL;
        ok = press(rack, VK_PRIOR, 1);
    } else if (argc == 6 && !wcscmp(action, L"capture-popup")) {
        ok = capture(popup(number(argv[4]), number(argv[5])));
    } else if (argc == 7 && !wcscmp(action, L"popup-key")) {
        unsigned key = number(argv[5]);
        unsigned repeat = number(argv[6]);
        ok = key != VK_PRIOR && press(popup(0, number(argv[4])), key, repeat);
    } else if (argc == 4 && !wcscmp(action, L"capture-menubar")) {
        ok = capture(menu_bar());
    } else if (argc == 8 && !wcscmp(action, L"menubar-click")) {
        /* FL opens the menu on press. A release could select the row under the physical cursor. */
        ok = mouse_down(menu_bar(), number(argv[4]), number(argv[5]), number(argv[6]), number(argv[7]));
    } else if (argc == 4 && !wcscmp(action, L"wait-save")) {
        printf("%d", !!save_dialog());
        ok = TRUE;
    } else if (argc == 6 && !wcscmp(action, L"submit-save")) {
        ok = save_filename(argv[4], argv[5]);
    } else if (argc == 5 && !wcscmp(action, L"wait-render")) {
        printf("%d", !!render_form(argv[4]));
        ok = TRUE;
    } else if (argc == 4 && !wcscmp(action, L"studio-ready")) {
        printf("%d", !!menu_bar());
        ok = TRUE;
    } else if (argc == 5 && !wcscmp(action, L"capture-render")) {
        ok = capture(render_form(argv[4]));
    } else if (argc == 5 && !wcscmp(action, L"capture-render-popup")) {
        if (render_form(argv[4])) ok = capture(owned(L"TQuickPopupMenuWindow", NULL, 0, 1));
    } else if (argc == 6 && !wcscmp(action, L"render-popup-key")) {
        if (render_form(argv[4])) {
            ok = press(owned(L"TQuickPopupMenuWindow", NULL, 0, 1), number(argv[5]), 1);
        }
    } else if (argc == 6 && !wcscmp(action, L"capture-render-panel")) {
        ok = capture(render_panel(argv[4], argv[5]));
    } else if (argc == 10 && !wcscmp(action, L"render-panel-click")) {
        HWND panel = render_panel(argv[4], argv[5]);
        if (!wcscmp(argv[5], L"Miscellaneous")) {
            ok = click(panel, number(argv[6]), number(argv[7]), number(argv[8]), number(argv[9]));
        } else if (!wcscmp(argv[5], L"Project type")) {
            ok = mouse_down(panel, number(argv[6]), number(argv[7]), number(argv[8]), number(argv[9]));
        }
    } else if (argc == 5 && !wcscmp(action, L"start-render")) {
        ok = press(render_form(argv[4]), VK_RETURN, 1);
    } else if (argc == 5 && !wcscmp(action, L"cancel-render")) {
        ok = press(render_form(argv[4]), VK_ESCAPE, 1);
    }
    if (!ok) fputs("Expected FL Studio window or controls were missing, changed, or unavailable.\n", stderr);
    return ok ? 0 : 1;
}
