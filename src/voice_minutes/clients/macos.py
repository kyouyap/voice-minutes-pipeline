"""macOS process policy required to read iCloud placeholders from a LaunchAgent."""

import ctypes
import sys


def enable_icloud_downloads() -> tuple[int | None, int | None]:
    """このプロセスへiCloud原音のローカル取得を許可する。"""
    if sys.platform != "darwin":
        return None, None
    lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
    get_policy = lib.getiopolicy_np
    get_policy.argtypes = [ctypes.c_int, ctypes.c_int]
    get_policy.restype = ctypes.c_int
    set_policy = lib.setiopolicy_np
    set_policy.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
    set_policy.restype = ctypes.c_int
    # Public sys/resource.h: VFS_MATERIALIZE_DATALESS_FILES=3, PROCESS=0, ON=2.
    # Opt in only this process (and children); does not change system settings,
    # TCC/sandbox permissions, file flags, or the user's other cloud folders.
    before = get_policy(3, 0)
    if before == -1 or set_policy(3, 0, 2) == -1:
        raise OSError(ctypes.get_errno(), "icloud_download_policy_failed")
    after = get_policy(3, 0)
    if after != 2:
        raise OSError(ctypes.get_errno(), "icloud_download_policy_not_enabled")
    return before, after
