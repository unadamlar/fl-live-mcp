#pragma once
static BOOL state_filename(const wchar_t *path, BOOL save, const wchar_t *extension, const wchar_t *filter) {
    const wchar_t *ext=wcsrchr(path,L'.');
    if (!ext || _wcsicmp(ext,extension) || wcslen(path)>=CAPTION_MAX ||
        wcsncmp(path,L"Z:\\",3) || (wcscmp(extension,L".nki") && IsWindowEnabled(main_window))) return FALSE;
    const wchar_t *title=save?L"Save":(!wcscmp(extension,L".nki")?L"Load":L"Open");
    HWND d=owned(L"#32770",title,0,1);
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
        !wcsstr(_wcslwr(text),filter)) return FALSE;
    return send_to_window(edit,WM_SETTEXT,0,(LPARAM)path,&result) && result &&
        send_to_window(edit,WM_GETTEXT,COUNT_OF(text),(LPARAM)text,&result) &&
        !wcscmp(path,text) && PostMessageW(ok,BM_CLICK,0,0);
}
