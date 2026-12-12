"""Windows checks the safety rules need: is this our own window, is the focused field a password field, and
keeping the relay token under the Windows user's own key (DPAPI)."""
import base64
import ctypes
import ctypes.wintypes as wt
import os
import sys
import threading

user32 = ctypes.WinDLL("user32", use_last_error=True)
ole32 = ctypes.WinDLL("ole32", use_last_error=True)
crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

user32.WindowFromPoint.argtypes = [wt.POINT]
user32.WindowFromPoint.restype = wt.HWND
user32.GetForegroundWindow.restype = wt.HWND
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
user32.GetAncestor.restype = wt.HWND
user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = wt.LONG


class _GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("flags", wt.DWORD), ("hwndActive", wt.HWND), ("hwndFocus", wt.HWND),
                ("hwndCapture", wt.HWND), ("hwndMenuOwner", wt.HWND), ("hwndMoveSize", wt.HWND),
                ("hwndCaret", wt.HWND), ("rcCaret", wt.RECT)]


user32.GetGUIThreadInfo.argtypes = [wt.DWORD, ctypes.POINTER(_GUITHREADINFO)]


# ---------------------------------------------------------------- our own windows
def _pid_of(hwnd) -> int:
    """The process that owns the window; 0 when Windows cannot say."""
    pid = wt.DWORD(0)
    if hwnd and user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)):
        return pid.value
    return 0


def owns_window(hwnd) -> bool | None:
    """The one ownership rule every check uses: True when the window is this process's, None when there is no window
    or Windows cannot say whose it is. Callers treat None as "ours" (refused, never picked)."""
    if not hwnd:
        return None
    pid = _pid_of(hwnd)
    return None if not pid else pid == os.getpid()


def own_window_at(x: int, y: int) -> bool | None:
    """True when the window under that screen point belongs to this process (a consent question, the tray menu).
    None when there is no window there, or Windows cannot say whose it is: the caller refuses rather than guesses."""
    return owns_window(user32.WindowFromPoint(wt.POINT(int(x), int(y))))


def own_window_foreground() -> bool | None:
    """True when this process has the keyboard; None when no window has it (focus is changing hands) or Windows
    cannot say whose it is."""
    return owns_window(user32.GetForegroundWindow())


# The shell's notification area: the taskbar (each screen's) and the overflow flyout, where this program's tray icon
# can sit.
SHELL_TRAY_CLASSES = frozenset({"Shell_TrayWnd", "Shell_SecondaryTrayWnd", "NotifyIconOverflowWindow",
                                "TopLevelWindowForOverflowXamlIsland"})


def on_shell_tray(x: int, y: int) -> bool | None:
    """True when that screen point is on the taskbar or the tray overflow; None when Windows cannot say."""
    hwnd = user32.WindowFromPoint(wt.POINT(int(x), int(y)))
    root = user32.GetAncestor(hwnd, 2) if hwnd else None   # GA_ROOT
    if not root:
        return None
    name = ctypes.create_unicode_buffer(64)
    if not user32.GetClassNameW(root, name, 64):
        return None
    return name.value in SHELL_TRAY_CLASSES


# ---------------------------------------------------------------- who is calling (local doors)
iphlpapi = ctypes.WinDLL("iphlpapi", use_last_error=True)
iphlpapi.GetExtendedTcpTable.argtypes = [ctypes.c_void_p, ctypes.POINTER(wt.DWORD), wt.BOOL, wt.ULONG, ctypes.c_int,
                                         wt.ULONG]
iphlpapi.GetExtendedTcpTable.restype = wt.DWORD
kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
kernel32.CreateToolhelp32Snapshot.restype = wt.HANDLE


class _TCPROW(ctypes.Structure):     # MIB_TCPROW_OWNER_PID
    _fields_ = [("state", wt.DWORD), ("local_addr", wt.DWORD), ("local_port", wt.DWORD),
                ("remote_addr", wt.DWORD), ("remote_port", wt.DWORD), ("pid", wt.DWORD)]


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD),
                ("th32ParentProcessID", wt.DWORD), ("pcPriClassBase", wt.LONG), ("dwFlags", wt.DWORD),
                ("szExeFile", wt.WCHAR * 260)]


kernel32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
kernel32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
_LOOPBACK = 0x0100007F                # 127.0.0.1 as the table stores it


def _port(raw: int) -> int:
    return ((raw & 0xFF) << 8) | ((raw >> 8) & 0xFF)


def _tcp_client_pid(client_port: int, server_port: int) -> int | None:
    """The process on the client end of the 127.0.0.1 connection client_port -> server_port."""
    size = wt.DWORD(0)
    iphlpapi.GetExtendedTcpTable(None, ctypes.byref(size), False, 2, 5, 0)   # AF_INET, TCP_TABLE_OWNER_PID_ALL
    for _ in range(3):
        buf = ctypes.create_string_buffer(size.value + 4096)
        size = wt.DWORD(len(buf))
        if iphlpapi.GetExtendedTcpTable(buf, ctypes.byref(size), False, 2, 5, 0) == 0:
            break
    else:
        return None
    count = ctypes.cast(buf, ctypes.POINTER(wt.DWORD))[0]
    rows = (_TCPROW * count).from_address(ctypes.addressof(buf) + ctypes.sizeof(wt.DWORD))
    found = [r.pid for r in rows if r.local_addr == _LOOPBACK and r.remote_addr == _LOOPBACK
             and _port(r.local_port) == client_port and _port(r.remote_port) == server_port]
    return found[0] if len(found) == 1 and found[0] else None


def _exe_of(pid: int) -> str | None:
    h = kernel32.OpenProcess(0x1000, False, pid)        # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = wt.DWORD(len(buf))
        return buf.value if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else None
    finally:
        kernel32.CloseHandle(h)


def _parent_of(pid: int) -> int | None:
    snap = kernel32.CreateToolhelp32Snapshot(2, 0)      # TH32CS_SNAPPROCESS
    if not snap or snap == wt.HANDLE(-1).value:
        return None
    try:
        e = _PROCESSENTRY32W()
        e.dwSize = ctypes.sizeof(e)
        ok = kernel32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            if e.th32ProcessID == pid:
                return e.th32ParentProcessID or None
            ok = kernel32.Process32NextW(snap, ctypes.byref(e))
        return None
    finally:
        kernel32.CloseHandle(snap)


def caller_program(client_port: int, server_port: int, own_exe: str | None = None) -> str | None:
    """The program behind a call on a local door, as Windows reports it (never as the caller describes itself): the
    process at the other end of the 127.0.0.1 connection, or, when that is this program's own stdio bridge, the
    program that started the bridge (the agent's harness). None when Windows cannot say: the agent is then asked
    each session."""
    try:
        pid = _tcp_client_pid(int(client_port), int(server_port))
        exe = _exe_of(pid) if pid else None
        if not exe:
            return None
        own = os.path.normcase(os.path.abspath(own_exe or sys.executable))
        if os.path.normcase(exe) == own:
            parent = _parent_of(pid)
            exe = _exe_of(parent) if parent else None
            if not exe or os.path.normcase(exe) == own:
                return None
        return os.path.normcase(exe)
    except Exception:
        return None


# ---------------------------------------------------------------- password fields
class _GUID(ctypes.Structure):
    _fields_ = [("a", wt.DWORD), ("b", wt.WORD), ("c", wt.WORD), ("d", ctypes.c_ubyte * 8)]

    @classmethod
    def parse(cls, text: str):
        h = text.replace("-", "")
        return cls(int(h[0:8], 16), int(h[8:12], 16), int(h[12:16], 16),
                   (ctypes.c_ubyte * 8)(*bytes.fromhex(h[16:32])))


_CLSID_CUIAutomation = _GUID.parse("ff48dba4-60ef-4201-aa87-54103eef594e")
_IID_IUIAutomation = _GUID.parse("30cbe57d-d9d0-452a-ab13-7ac5ac4825ee")
ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wt.DWORD]
ole32.CoInitializeEx.restype = ctypes.c_long
ole32.CoCreateInstance.argtypes = [ctypes.POINTER(_GUID), ctypes.c_void_p, wt.DWORD, ctypes.POINTER(_GUID),
                                   ctypes.POINTER(ctypes.c_void_p)]
ole32.CoCreateInstance.restype = ctypes.c_long

# vtable slots (UIAutomationClient.h): IUnknown is 0-2.
_RELEASE, _GET_FOCUSED_ELEMENT, _GET_CURRENT_IS_PASSWORD = 2, 8, 35
_ES_PASSWORD, _GWL_STYLE = 0x0020, -16
_local = threading.local()


def _method(obj, slot, *argtypes):
    vtable = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(vtable[slot])


def _automation():
    """One UI Automation client per thread (COM objects stay on the thread that made them)."""
    if getattr(_local, "uia", None) is None:
        ole32.CoInitializeEx(None, 0)  # COINIT_MULTITHREADED; "already initialised" is fine
        obj = ctypes.c_void_p()
        hr = ole32.CoCreateInstance(ctypes.byref(_CLSID_CUIAutomation), None, 1 | 4,  # in-proc or local server
                                    ctypes.byref(_IID_IUIAutomation), ctypes.byref(obj))
        if hr < 0 or not obj.value:
            raise OSError("UI Automation is not available (0x%08x)" % (hr & 0xFFFFFFFF))
        _local.uia = obj
    return _local.uia


def _uia_focused_is_password() -> bool:
    uia = _automation()
    element = ctypes.c_void_p()
    hr = _method(uia, _GET_FOCUSED_ELEMENT, ctypes.POINTER(ctypes.c_void_p))(uia, ctypes.byref(element))
    if hr < 0 or not element.value:
        raise OSError("no focused element (0x%08x)" % (hr & 0xFFFFFFFF))
    try:
        flag = wt.BOOL(0)
        hr = _method(element, _GET_CURRENT_IS_PASSWORD, ctypes.POINTER(wt.BOOL))(element, ctypes.byref(flag))
        if hr < 0:
            raise OSError("IsPassword failed (0x%08x)" % (hr & 0xFFFFFFFF))
        return bool(flag.value)
    finally:
        _method(element, _RELEASE)(element)


def _win32_focused_is_password() -> bool:
    """Classic Win32 edit controls with the password style, without asking the accessibility tree."""
    info = _GUITHREADINFO(cbSize=ctypes.sizeof(_GUITHREADINFO))
    if not user32.GetGUIThreadInfo(0, ctypes.byref(info)) or not info.hwndFocus:
        return False
    name = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(info.hwndFocus, name, 64)
    return name.value.lower() == "edit" and bool(user32.GetWindowLongW(info.hwndFocus, _GWL_STYLE) & _ES_PASSWORD)


def focused_is_password() -> bool | None:
    """True: the focused field hides what is typed. False: it does not. None: Windows could not say."""
    try:
        if _win32_focused_is_password():
            return True
    except Exception:
        pass
    try:
        return _uia_focused_is_password()
    except Exception:
        return None


# ---------------------------------------------------------------- DPAPI
class _BLOB(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


crypt32.CryptProtectData.argtypes = [ctypes.POINTER(_BLOB), wt.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p,
                                     ctypes.c_void_p, wt.DWORD, ctypes.POINTER(_BLOB)]
crypt32.CryptUnprotectData.argtypes = [ctypes.POINTER(_BLOB), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                       ctypes.c_void_p, wt.DWORD, ctypes.POINTER(_BLOB)]
kernel32.LocalFree.argtypes = [ctypes.c_void_p]


def _crypt(fn, data: bytes) -> bytes:
    src = _BLOB(len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)), ctypes.POINTER(ctypes.c_char)))
    out = _BLOB()
    args = (ctypes.byref(src), None, None, None, None, 0x1, ctypes.byref(out))  # CRYPTPROTECT_UI_FORBIDDEN
    if not fn(*args):
        raise OSError(ctypes.get_last_error(), "Windows could not protect the pairing token")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def protect(text: str) -> str:
    """Encrypt for this Windows user only: another user on the same PC cannot read it."""
    return base64.b64encode(_crypt(crypt32.CryptProtectData, text.encode("utf-8"))).decode("ascii")


def unprotect(blob: str) -> str:
    return _crypt(crypt32.CryptUnprotectData, base64.b64decode(blob)).decode("utf-8")
