/* Reuse the same process, ownership, dialog and bounded messaging checks. */
#define wmain fl_common_main
#include "fl_window.c"
#undef wmain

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

static BOOL filename(const wchar_t *path,BOOL save) {
    const wchar_t *ext=wcsrchr(path,L'.');
    if (!ext || _wcsicmp(ext,L".fnv") || wcslen(path)>=CAPTION_MAX ||
        wcsncmp(path,L"Z:\\",3) || IsWindowEnabled(main_window)) return FALSE;
    HWND d=owned(L"#32770",save?L"Save":L"Open",0,1);
    if (!d) return FALSE;
    HWND edit=GetDlgItem(d,1152),ok=GetDlgItem(d,IDOK),format=GetDlgItem(d,1136);
    if (!available(edit) || !has_class(edit,L"Edit") || !available(ok) ||
        !has_class(ok,L"Button") || !has_title(ok,save?L"Save":L"&Open") ||
        !available(format) || !has_class(format,L"ComboBox")) return FALSE;
    DWORD_PTR index,n,result;
    wchar_t text[CAPTION_MAX]={0};
    if (!send_to_window(format,CB_GETCURSEL,0,0,&index) || index==(DWORD_PTR)CB_ERR ||
        !send_to_window(format,CB_GETLBTEXTLEN,index,0,&n) || n>=COUNT_OF(text) ||
        !send_to_window(format,CB_GETLBTEXT,index,(LPARAM)text,&result) ||
        (!wcsstr(text,L"*.fnv") && !wcsstr(text,L"*.FNV"))) return FALSE;
    return send_to_window(edit,WM_SETTEXT,0,(LPARAM)path,&result) && result &&
        send_to_window(edit,WM_GETTEXT,COUNT_OF(text),(LPARAM)text,&result) &&
        !wcscmp(path,text) && PostMessageW(ok,BM_CLICK,0,0);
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
        ok=filename(argv[4],!wcscmp(argv[1],L"save"));
    return ok?0:3;
}
