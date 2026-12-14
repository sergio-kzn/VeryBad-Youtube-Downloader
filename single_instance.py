"""Single-instance guard using a Win32 mutex and window activation.

- CreateMutexW + ERROR_ALREADY_EXISTS for locking
- FindWindowW + PostMessageW for activation (by window title)

API used by webview_app.py:
    guard = SingleInstanceGuard()
    if not guard.try_lock():
        guard.notify_running_instance()
        sys.exit(0)
    guard.start_server(callback)  # no-op for compatibility
"""
import ctypes
import sys

# Win32 constants
ERROR_ALREADY_EXISTS = 183
WM_USER = 0x0400
WM_SHOW_WINDOW = WM_USER + 1

APP_TITLE = "VeryBad YouTube Downloader"
MUTEX_NAME = "Global\\VeryBadYoutubeDownloader_Mutex"


class SingleInstanceGuard:
    """Guard single application instance using win32 mutex."""

    def __init__(self):
        self._mutex = None
        self._locked = False
        self._on_activate = None

    def try_lock(self) -> bool:
        """Acquire mutex. Returns False if another instance holds it."""
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.GetLastError.argtypes = []
        kernel32.GetLastError.restype = ctypes.c_uint32
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int

        self._mutex = kernel32.CreateMutexW(None, False, MUTEX_NAME)
        last_error = kernel32.GetLastError()
        if last_error == ERROR_ALREADY_EXISTS:
            if self._mutex:
                kernel32.CloseHandle(self._mutex)
            self._mutex = None
            return False
        self._locked = True
        return True

    def notify_running_instance(self) -> bool:
        """Wake up the running instance by posting message to its window."""
        user32 = ctypes.windll.user32
        user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
        user32.FindWindowW.restype = ctypes.c_void_p
        user32.PostMessageW.argtypes = [
            ctypes.c_void_p, ctypes.c_uint32,
            ctypes.c_void_p, ctypes.c_void_p]
        user32.PostMessageW.restype = ctypes.c_int

        hwnd = user32.FindWindowW(None, APP_TITLE)
        if not hwnd:
            return False
        user32.PostMessageW(hwnd, WM_SHOW_WINDOW, 0, 0)
        return True

    def start_server(self, on_activate) -> bool:
        """No-op: activation handled via window message.
        Kept for API compatibility with webview_app.py."""
        self._on_activate = on_activate
        return True

    def shutdown(self):
        """Release mutex."""
        if self._locked and self._mutex:
            kernel32 = ctypes.windll.kernel32
            kernel32.ReleaseMutex.argtypes = [ctypes.c_void_p]
            kernel32.ReleaseMutex.restype = ctypes.c_int
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel32.CloseHandle.restype = ctypes.c_int
            kernel32.ReleaseMutex(self._mutex)
            kernel32.CloseHandle(self._mutex)
            self._mutex = None
            self._locked = False
