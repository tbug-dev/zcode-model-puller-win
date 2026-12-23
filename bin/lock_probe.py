"""Exit 0 if the asar can be opened exclusively (lock released), else 1."""
import ctypes
import sys
from ctypes import wintypes

k = ctypes.WinDLL("kernel32", use_last_error=True)
k.CreateFileW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
]
k.CreateFileW.restype = wintypes.HANDLE
k.CloseHandle.argtypes = [wintypes.HANDLE]

path = sys.argv[1]
h = k.CreateFileW(path, 0xC0000000, 0, None, 3, 0x80, None)
if h in (wintypes.HANDLE(-1).value, None):
    sys.exit(1)
k.CloseHandle(h)
sys.exit(0)
