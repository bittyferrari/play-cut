"""程序相關的 Windows 小工具：乾淨地啟動新程序、確實結束自己、查出誰鎖住檔案。

為什麼不用 QProcess.startDetached 啟動自己：
Qt 在 Windows 上呼叫 CreateProcess 時固定 bInheritHandles=TRUE，舊程序裡所有
「可繼承」的 handle 都會複製一份到新程序。只要有元件（例如檔案總管的縮圖 / 解碼
外掛）用可繼承的方式開著影片，那個 handle 就會跟著進到系統匣待命的新程序 ——
舊程序結束了，影片還是被新程序鎖著，直到它也被關掉為止。
"""
from __future__ import annotations

import os
import subprocess
import sys

from .ffio import app_root

_IS_WIN = sys.platform == "win32"


def base_dir() -> str:
    """PlayCut 自己的資料夾（拿來當工作目錄，不要停在影片的資料夾）。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return str(app_root())


def spawn_detached(args: list[str], extra_env: dict[str, str] | None = None) -> bool:
    """用目前的執行檔啟動一個獨立的新程序，**不繼承任何 handle**。"""
    env = dict(os.environ)
    # PyInstaller 單一檔版：要求新程序自己解壓一份，不要共用我們的暫存資料夾
    # （我們一結束那個資料夾就會被刪掉）
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    env.update(extra_env or {})
    kw: dict = {}
    if _IS_WIN:
        kw["creationflags"] = 0x08000000          # CREATE_NO_WINDOW
    else:
        kw["start_new_session"] = True
    try:
        # close_fds=True 而且不重新導向 stdio → CreateProcess(bInheritHandles=FALSE)
        subprocess.Popen([sys.executable, *args], close_fds=True, cwd=base_dir(),
                         env=env, **kw)
        return True
    except OSError:
        return False


def hard_exit(code: int = 0, flush_clipboard: bool = False) -> None:
    """立刻結束這個程序，不跑任何收尾。呼叫前要先把該存的都存好。

    os._exit 在 Windows 上仍會執行每個 DLL 的卸載程式（顯示卡驅動、shell 外掛…），
    有機會卡死；TerminateProcess 不會，系統保證把所有 handle 收回。
    """
    if _IS_WIN:
        import ctypes
        if flush_clipboard:
            # 截圖複製到剪貼簿時內容由我們的程序提供，結束前要交給系統保管
            try:
                ctypes.windll.ole32.OleFlushClipboard()
            except Exception:
                pass
        k32 = ctypes.WinDLL("kernel32")
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        k32.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        k32.TerminateProcess(k32.GetCurrentProcess(), code)
    os._exit(code)


def delete_blocked(path: str) -> bool:
    """Windows：檔案現在是不是被某個程式佔用而刪不掉。

    用 DELETE 權限 + 完全共用試開一次：只有當某個程式開著這個檔而且不允許別人刪除時
    才會是 ERROR_SHARING_VIOLATION。不讀內容，不會觸發防毒掃描。
    其他錯誤（權限、檔案不存在…）跟「被佔用」無關，回傳 False。
    """
    if not _IS_WIN:
        return False
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                                wintypes.HANDLE]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    # DELETE, FILE_SHARE_READ|WRITE|DELETE, OPEN_EXISTING
    h = k32.CreateFileW(path, 0x00010000, 0x7, None, 3, 0, None)
    if h and h != ctypes.c_void_p(-1).value:
        k32.CloseHandle(h)
        return False
    return ctypes.get_last_error() == 32          # ERROR_SHARING_VIOLATION


def locking_processes(path: str) -> list[tuple[int, str]]:
    """Windows：用 Restart Manager 查出哪些程序開著這個檔案，回傳 [(pid, 名稱)]。"""
    if not _IS_WIN:
        return []
    import ctypes
    from ctypes import wintypes

    class _Unique(ctypes.Structure):
        _fields_ = [("pid", wintypes.DWORD), ("start", wintypes.FILETIME)]

    class _Info(ctypes.Structure):
        _fields_ = [("proc", _Unique), ("app", wintypes.WCHAR * 256),
                    ("service", wintypes.WCHAR * 64), ("type", ctypes.c_int),
                    ("status", wintypes.ULONG), ("session", wintypes.DWORD),
                    ("restartable", wintypes.BOOL)]

    try:
        rm = ctypes.WinDLL("rstrtmgr")
        session = wintypes.DWORD()
        key = ctypes.create_unicode_buffer(33)
        if rm.RmStartSession(ctypes.byref(session), 0, key):
            return []
        try:
            files = (wintypes.LPCWSTR * 1)(path)
            if rm.RmRegisterResources(session, 1, files, 0, None, 0, None):
                return []
            infos = (_Info * 32)()
            needed, count = wintypes.UINT(), wintypes.UINT(len(infos))
            reason = wintypes.DWORD()
            if rm.RmGetList(session, ctypes.byref(needed), ctypes.byref(count),
                            infos, ctypes.byref(reason)):
                return []
            return [(i.proc.pid, i.app) for i in infos[:count.value]]
        finally:
            rm.RmEndSession(session)
    except Exception:
        return []
