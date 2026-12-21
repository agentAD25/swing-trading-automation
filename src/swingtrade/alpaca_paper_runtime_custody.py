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
_MAX_KEY = 8192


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


def protect_key_bytes(plain: bytes) -> bytes:
    """Protect one delegated signing key. Root-key custody is refused here."""

    if sys.platform != "win32":
        raise GrantError("RUNTIME_PLATFORM_DENIED")
    if plain == b"" or len(plain) > _MAX_KEY:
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
    """Return the PostgreSQL App Password from custody or fail closed."""

    require_enrolled_identity()
    return _read_named_secret(APP_RUNTIME_PASSWORD_TARGET, "app-runtime.dpapi")


def read_delegated_signer_pem() -> bytes:
    """Return the delegated signer PEM from DPAPI custody or fail closed."""

    require_enrolled_identity()
    path = custody_directory() / "delegated-signer.dpapi"
    if not path.is_file():
        raise GrantError("DELEGATED_SIGNER_UNAVAILABLE")
    return unprotect_bytes(path.read_bytes())


def record_enrolled_identity(sid: str) -> Path:
    """Record the Windows SID that enrolled runtime custody. SID is not a secret."""

    if sid == "":
        raise GrantError("RUNTIME_IDENTITY_ACCESS_FAILURE")
    directory = custody_directory()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "enrolled-sid.txt"
    path.write_text(sid + "\n", encoding="utf-8")
    return path


def require_enrolled_identity() -> None:
    """Refuse custody reads unless the enrolled Windows SID matches."""

    path = custody_directory() / "enrolled-sid.txt"
    if not path.is_file():
        raise GrantError("RUNTIME_IDENTITY_ACCESS_FAILURE")
    enrolled = path.read_text(encoding="utf-8").strip()
    current = current_windows_sid()
    if enrolled == "" or current == "" or enrolled != current:
        raise GrantError("RUNTIME_IDENTITY_ACCESS_FAILURE")


def current_windows_sid() -> str:
    """Return the current process Windows SID. This is not a credential."""

    if sys.platform != "win32":
        raise GrantError("RUNTIME_PLATFORM_DENIED")
    import ctypes
    from ctypes import wintypes

    token_query = 0x0008
    token_user = 1
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    token = wintypes.HANDLE()
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    advapi32.OpenProcessToken.argtypes = (
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    )
    advapi32.OpenProcessToken.restype = wintypes.BOOL
    process = kernel32.GetCurrentProcess()
    if not advapi32.OpenProcessToken(process, token_query, ctypes.byref(token)):
        raise GrantError("RUNTIME_IDENTITY_ACCESS_FAILURE")
    try:
        size = wintypes.DWORD(0)
        advapi32.GetTokenInformation(token, token_user, None, 0, ctypes.byref(size))
        buffer = ctypes.create_string_buffer(size.value)
        if not advapi32.GetTokenInformation(
            token,
            token_user,
            buffer,
            size,
            ctypes.byref(size),
        ):
            raise GrantError("RUNTIME_IDENTITY_ACCESS_FAILURE")
        sid_ptr = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p)).contents
        sid_text = wintypes.LPWSTR()
        if not advapi32.ConvertSidToStringSidW(sid_ptr, ctypes.byref(sid_text)):
            raise GrantError("RUNTIME_IDENTITY_ACCESS_FAILURE")
        try:
            value = sid_text.value
            if value is None or value == "":
                raise GrantError("RUNTIME_IDENTITY_ACCESS_FAILURE")
            return value
        finally:
            kernel32.LocalFree(sid_text)
    finally:
        kernel32.CloseHandle(token)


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
