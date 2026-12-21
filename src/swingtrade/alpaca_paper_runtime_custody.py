"""Windows runtime credential custody. Secrets are never logged.

Unattended runtime reads only named custody targets. Missing custody fails
closed. This module does not submit orders or contact LIVE.
"""

from __future__ import annotations

import sys
from pathlib import Path

from swingtrade.alpaca_paper_grant import GrantError

SIGNING_PASSPHRASE_TARGET = "swing-trading/lane2/alpaca/paper/signing-passphrase"
APP_RUNTIME_PASSWORD_TARGET = "swing-trading/lane2/postgres/app-runtime"
DPAPI_DIR_NAME = "swing-trading/lane2/runtime-custody"
_MAX_SECRET = 512


def custody_directory() -> Path:
    """Return the per-user DPAPI custody directory."""

    local = Path.home() / "AppData" / "Local" / DPAPI_DIR_NAME.replace("/", "\\")
    return local


def protect_bytes(plain: bytes) -> bytes:
    """Protect bytes with current-user DPAPI."""

    if sys.platform != "win32":
        raise GrantError("RUNTIME_PLATFORM_DENIED")
    if plain == b"" or len(plain) > _MAX_SECRET:
        raise GrantError("CUSTODY_MATERIAL_REJECTED")
    return _crypt_protect(plain)


def unprotect_bytes(blob: bytes) -> bytes:
    """Unprotect a current-user DPAPI blob."""

    if sys.platform != "win32":
        raise GrantError("RUNTIME_PLATFORM_DENIED")
    if blob == b"":
        raise GrantError("CREDENTIAL_UNAVAILABLE")
    return _crypt_unprotect(blob)


def read_app_runtime_password() -> str:
    """Return the application-runtime password from custody or fail closed."""

    return _read_named_secret(APP_RUNTIME_PASSWORD_TARGET, "app-runtime.dpapi")


def read_signing_passphrase_for_enrollment_check() -> str:
    """Read the root signing passphrase only for attended enrollment checks.

    The unattended runtime must not call this function.
    """

    return _read_named_secret(SIGNING_PASSPHRASE_TARGET, "signing-passphrase.dpapi")


def custody_available(target: str) -> bool:
    """Return True when a named custody target can be read. No secret is returned."""

    try:
        if target == APP_RUNTIME_PASSWORD_TARGET:
            secret = read_app_runtime_password()
        elif target == SIGNING_PASSPHRASE_TARGET:
            secret = read_signing_passphrase_for_enrollment_check()
        else:
            return False
    except GrantError:
        return False
    present = secret != ""
    secret = ""
    return present


def _read_named_secret(target: str, dpapi_name: str) -> str:
    cred = _cred_read(target)
    if cred != "":
        return cred
    path = custody_directory() / dpapi_name
    if not path.is_file():
        raise GrantError("CREDENTIAL_UNAVAILABLE")
    plain = unprotect_bytes(path.read_bytes())
    try:
        text = plain.decode("utf-8")
    except UnicodeError:
        raise GrantError("MALFORMED_MATERIAL") from None
    if text == "":
        raise GrantError("CREDENTIAL_UNAVAILABLE")
    return text


def _cred_read(target: str) -> str:
    if sys.platform != "win32":
        return ""
    if target not in {SIGNING_PASSPHRASE_TARGET, APP_RUNTIME_PASSWORD_TARGET}:
        raise GrantError("CREDENTIAL_TARGET_DENIED")
    try:
        import ctypes
        from ctypes import wintypes
    except ImportError:
        return ""

    class CredentialRecord(ctypes.Structure):
        _fields_ = (
            ("Flags", wintypes.DWORD),
            ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR),
            ("Comment", wintypes.LPWSTR),
            ("LastWritten", wintypes.FILETIME),
            ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.POINTER(ctypes.c_char)),
            ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD),
            ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR),
            ("UserName", wintypes.LPWSTR),
        )

    library = ctypes.WinDLL("advapi32")
    library.CredReadW.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.POINTER(CredentialRecord)),
    )
    library.CredReadW.restype = wintypes.BOOL
    library.CredFree.argtypes = (ctypes.c_void_p,)
    pointer = ctypes.POINTER(CredentialRecord)()
    found = library.CredReadW(target, 1, 0, ctypes.byref(pointer))
    if not found or not pointer:
        return ""
    try:
        record = pointer.contents
        size = int(record.CredentialBlobSize)
        blob = record.CredentialBlob
        if size <= 0 or size > _MAX_SECRET or not blob:
            raise GrantError("MALFORMED_MATERIAL")
        raw = ctypes.string_at(blob, size)
        if size % 2 == 0:
            try:
                text = raw.decode("utf-16-le").rstrip("\x00")
                if text:
                    return text
            except UnicodeError:
                pass
        return raw.decode("utf-8")
    finally:
        library.CredFree(pointer)


def _crypt_protect(plain: bytes) -> bytes:
    return _crypt(plain, protect=True)


def _crypt_unprotect(blob: bytes) -> bytes:
    return _crypt(blob, protect=False)


def _crypt(data: bytes, *, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class DataBlob(ctypes.Structure):
        _fields_ = (("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char)))

    crypt32 = ctypes.WinDLL("crypt32")
    kernel32 = ctypes.WinDLL("kernel32")
    buffer = ctypes.create_string_buffer(data, len(data))
    incoming = DataBlob(
        len(data),
        ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)),
    )
    outgoing = DataBlob()
    function = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    function.argtypes = (
        ctypes.POINTER(DataBlob),
        wintypes.LPCWSTR,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(DataBlob),
    )
    function.restype = wintypes.BOOL
    if not function(ctypes.byref(incoming), None, None, None, None, 0, ctypes.byref(outgoing)):
        raise GrantError("CUSTODY_UNAVAILABLE")
    try:
        return ctypes.string_at(outgoing.pbData, outgoing.cbData)
    finally:
        kernel32.LocalFree(outgoing.pbData)
