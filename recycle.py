"""Send files to the Windows Recycle Bin, the way Delete does in Explorer.

Windows' own file operation (SHFileOperationW with "allow undo") does the work. One trap: on a drive that has no
Recycle Bin (most USB sticks and SD cards, network drives) the same call deletes the file for good, silently. So
only files on fixed local drives are sent; for anything else `can_recycle` is False and the caller keeps the file
somewhere safe instead. Windows also deletes outright a file too big for the bin; it's asked to warn first.
"""

import ctypes
import os
import sys
from ctypes import wintypes
from pathlib import Path

DRIVE_FIXED = 3
FO_DELETE = 3
FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO, FOF_NOERRORUI, FOF_WANTNUKEWARNING = 0x4, 0x10, 0x40, 0x400, 0x4000


class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("wFunc", ctypes.c_uint), ("pFrom", ctypes.c_wchar_p),
                ("pTo", ctypes.c_wchar_p), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", ctypes.c_wchar_p)]


def can_recycle(path: Path) -> bool:
    """True when `path` is on a fixed local drive, which has a Recycle Bin."""
    if sys.platform != "win32":
        return False
    p = os.path.abspath(str(path))
    if p.startswith("\\\\"):
        return False  # network share: no Recycle Bin
    drive = os.path.splitdrive(p)[0]
    if not drive:
        return False
    return ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == DRIVE_FIXED


def send(path: Path) -> bool:
    """Put one file in the Recycle Bin. True only if Windows reports success and the file is gone from its folder."""
    if not can_recycle(path):
        return False
    p = os.path.abspath(str(path))
    buf = ctypes.create_unicode_buffer(p + "\0")  # the list of files ends with two nulls
    op = _SHFILEOPSTRUCTW(hwnd=None, wFunc=FO_DELETE, pFrom=ctypes.cast(buf, ctypes.c_wchar_p), pTo=None,
                          fFlags=FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI | FOF_WANTNUKEWARNING)
    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    return result == 0 and not op.fAnyOperationsAborted and not os.path.exists(p)
