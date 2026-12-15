"""Recognize cloud placeholders from metadata without opening the file."""
from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

SF_DATALESS = getattr(stat, "SF_DATALESS", 0x40000000)  # File Provider: content not on disk
PLACEHOLDER_XATTR = b"com.dropbox.placeholder"  # legacy Dropbox online-only file
_LIBC = None


def file_flags(info: os.stat_result) -> int:
    return getattr(info, "st_flags", 0)


def has_placeholder_xattr(path: Path) -> bool:
    """Whether *path* carries the legacy Dropbox placeholder xattr; reads no content."""
    global _LIBC
    if sys.platform != "darwin":
        return False
    try:
        import ctypes
        if _LIBC is None:
            libc = ctypes.CDLL(None, use_errno=True)
            libc.getxattr.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p,
                                      ctypes.c_size_t, ctypes.c_uint32, ctypes.c_int]
            libc.getxattr.restype = ctypes.c_ssize_t
            _LIBC = libc
        return _LIBC.getxattr(os.fsencode(path), PLACEHOLDER_XATTR, None, 0, 0, 0) >= 0
    except (OSError, AttributeError):
        return False


def is_online_only(path: Path, info: os.stat_result) -> bool:
    """Content not on disk: `SF_DATALESS`, or a zero-byte legacy Dropbox placeholder."""
    if file_flags(info) & SF_DATALESS:
        return True
    return stat.S_ISREG(info.st_mode) and info.st_size == 0 and has_placeholder_xattr(path)


def path_online_only(path: Path | str) -> bool:
    """`is_online_only` from a fresh `stat`; False when *path* cannot be stat'ed."""
    try:
        return is_online_only(Path(path), os.stat(path))
    except OSError:
        return False
