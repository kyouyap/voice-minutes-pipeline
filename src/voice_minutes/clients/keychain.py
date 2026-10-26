"""Store a token without putting it in a subprocess argument or an env file."""

import ctypes as c
import getpass

SERVICE = "voice-minutes-pipeline.notion"


def store_token(token: str) -> None:
    """既存状態の技術操作を実行する。"""
    sec = c.CDLL("/System/Library/Frameworks/Security.framework/Security")
    cf = c.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    add = sec.SecKeychainAddGenericPassword
    add.argtypes = [
        c.c_void_p,
        c.c_uint32,
        c.c_char_p,
        c.c_uint32,
        c.c_char_p,
        c.c_uint32,
        c.c_void_p,
        c.POINTER(c.c_void_p),
    ]
    add.restype = c.c_int32
    find = sec.SecKeychainFindGenericPassword
    find.argtypes = [
        c.c_void_p,
        c.c_uint32,
        c.c_char_p,
        c.c_uint32,
        c.c_char_p,
        c.c_void_p,
        c.c_void_p,
        c.POINTER(c.c_void_p),
    ]
    find.restype = c.c_int32
    modify = sec.SecKeychainItemModifyAttributesAndData
    modify.argtypes = [c.c_void_p, c.c_void_p, c.c_uint32, c.c_void_p]
    modify.restype = c.c_int32
    cf.CFRelease.argtypes = [c.c_void_p]
    service, account, secret = (
        SERVICE.encode(),
        getpass.getuser().encode(),
        token.encode(),
    )
    if not secret:
        raise ValueError("empty_token")
    item = c.c_void_p()
    status = add(
        None,
        len(service),
        service,
        len(account),
        account,
        len(secret),
        secret,
        c.byref(item),
    )
    if status == -25299:
        status = find(
            None,
            len(service),
            service,
            len(account),
            account,
            None,
            None,
            c.byref(item),
        )
        if status == 0:
            status = modify(item, None, len(secret), secret)
    if item.value:
        cf.CFRelease(item)
    if status:
        raise RuntimeError("keychain_status_" + str(status))
