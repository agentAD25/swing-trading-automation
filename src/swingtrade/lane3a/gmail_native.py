"""Windows Credential Manager bindings for the Lane 3A target only."""

from __future__ import annotations

import sys

from swingtrade.gmail_credential.identity import CRED_TYPE_GENERIC
from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gmail_grant import LANE3A_CUSTODY_TARGET

_MAX_SECRET = 4096


class FakeNativeBindings:
    """Injected OS boundary. This class never loads advapi32."""

    def __init__(self) -> None:
        self.rows: dict[str, tuple[bytes, int, int, str]] = {}
        self.current_user = "lane3a-test-user"
        self.read_fault: str | None = None
        self.write_fault: str | None = None
        self.free_fault = False
        self.calls: list[str] = []
        self.freed = 0
        self._live: dict[int, bytes] = {}
        self._next = 1

    def cred_read(self, target: str, pointer: list[object]) -> bool:
        self.calls.append("read")
        if target != LANE3A_CUSTODY_TARGET:
            return False
        if self.read_fault == "missing":
            return False
        if self.read_fault == "native_api_failure":
            raise OSError("native")
        row = self.rows.get(target)
        if row is None:
            return False
        alloc = self._next
        self._next += 1
        material, persist, cred_type, user = row
        self._live[alloc] = material
        pointer[0] = (alloc, material, persist, cred_type, user)
        return True

    def copy_blob(self, pointer: list[object]) -> tuple[object, object, object, object]:
        held = pointer[0]
        if type(held) is not tuple or len(held) != 5:
            raise TradeCompletionRejected("fail_closed")
        _alloc, material, persist, cred_type, user = held
        user_ok = user == self.current_user
        if self.read_fault == "incorrect_windows_user":
            user_ok = False
        if self.read_fault == "corrupt":
            material = b""
        return material, persist, cred_type, user_ok

    def cred_write(self, target: str, material: bytes, persist: int, cred_type: int) -> bool:
        self.calls.append("write")
        if target != LANE3A_CUSTODY_TARGET:
            return False
        if self.write_fault == "failed_storage":
            return False
        if self.write_fault == "ambiguous_write":
            self.rows[target] = (bytes(material), persist, cred_type, self.current_user)
            raise OSError("uncertain")
        self.rows[target] = (bytes(material), persist, cred_type, self.current_user)
        return True

    def cred_delete(self, target: str) -> bool:
        self.calls.append("delete")
        if target != LANE3A_CUSTODY_TARGET:
            return False
        return self.rows.pop(target, None) is not None

    def cred_free(self, pointer: list[object]) -> None:
        self.calls.append("free")
        if self.free_fault:
            raise OSError("free")
        held = pointer[0]
        if type(held) is tuple and type(held[0]) is int:
            self._live.pop(held[0], None)
        pointer[0] = None
        self.freed += 1


class WindowsAdvapi32Bindings:
    """Real Windows Credential Manager calls. Construction is fail-closed."""

    def __init__(
        self,
        *,
        operational_authorized: object = False,
        operational_authority: object = None,
    ) -> None:
        from swingtrade.lane3a.gmail_operational import operational_authority_allowed

        del operational_authorized
        if not operational_authority_allowed(operational_authority):
            raise TradeCompletionRejected("NATIVE_CUSTODY_UNAUTHORIZED")
        if sys.platform != "win32":
            raise TradeCompletionRejected("UNSUPPORTED_OS")
        self._load()

    def cred_read(self, target: str, pointer: list[object]) -> bool:
        if target != LANE3A_CUSTODY_TARGET:
            raise TradeCompletionRejected("CREDENTIAL_TARGET_REJECTED")
        holder = self._holder_type()
        if self._cred_read(target, 1, 0, self._ctypes.byref(holder)) == 0 or not holder:
            return False
        pointer[0] = holder
        return True

    def copy_blob(self, pointer: list[object]) -> tuple[object, object, object, object]:
        holder: object = pointer[0]
        contents = holder.contents  # type: ignore[attr-defined]
        size = int(contents.blob_size)
        if size < 1 or size > _MAX_SECRET or not contents.blob:
            raise TradeCompletionRejected("fail_closed")
        raw = self._ctypes.string_at(contents.blob, size)
        user_ok = self._current_user() == str(contents.user_name or "")
        return bytes(raw), int(contents.persist), int(contents.type), user_ok

    def cred_write(self, target: str, material: bytes, persist: int, cred_type: int) -> bool:
        if target != LANE3A_CUSTODY_TARGET or cred_type != CRED_TYPE_GENERIC:
            raise TradeCompletionRejected("CREDENTIAL_TARGET_REJECTED")
        blob = (self._ctypes.c_ubyte * len(material)).from_buffer_copy(material)
        credential = self._credential_type()
        credential.type = cred_type  # type: ignore[attr-defined]
        credential.target_name = target  # type: ignore[attr-defined]
        credential.blob_size = len(material)  # type: ignore[attr-defined]
        credential.blob = self._ctypes.cast(  # type: ignore[attr-defined]
            blob, self._ctypes.POINTER(self._ctypes.c_ubyte)
        )
        credential.persist = persist  # type: ignore[attr-defined]
        credential.user_name = self._current_user()  # type: ignore[attr-defined]
        wrote = self._cred_write(self._ctypes.byref(credential), 0) != 0
        self._ctypes.memset(blob, 0, len(material))
        return bool(wrote)

    def cred_delete(self, target: str) -> bool:
        if target != LANE3A_CUSTODY_TARGET:
            raise TradeCompletionRejected("CREDENTIAL_TARGET_REJECTED")
        deleted = self._cred_delete(target, 1, 0) != 0
        return bool(deleted)

    def cred_free(self, pointer: list[object]) -> None:
        holder = pointer[0]
        if holder:
            self._cred_free(holder)
        pointer[0] = None

    def _load(self) -> None:
        import ctypes

        self._ctypes = ctypes

        class _FileTime(ctypes.Structure):
            _fields_ = [("low", ctypes.c_uint32), ("high", ctypes.c_uint32)]

        class _Credential(ctypes.Structure):
            _fields_ = [
                ("flags", ctypes.c_uint32),
                ("type", ctypes.c_uint32),
                ("target_name", ctypes.c_wchar_p),
                ("comment", ctypes.c_wchar_p),
                ("last_written", _FileTime),
                ("blob_size", ctypes.c_uint32),
                ("blob", ctypes.POINTER(ctypes.c_ubyte)),
                ("persist", ctypes.c_uint32),
                ("attribute_count", ctypes.c_uint32),
                ("attributes", ctypes.c_void_p),
                ("target_alias", ctypes.c_wchar_p),
                ("user_name", ctypes.c_wchar_p),
            ]

        library = ctypes.WinDLL("advapi32", use_last_error=True)
        cred_read = library.CredReadW
        cred_read.argtypes = [
            ctypes.c_wchar_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.POINTER(_Credential)),
        ]
        cred_read.restype = ctypes.c_int
        cred_write = library.CredWriteW
        cred_write.argtypes = [ctypes.POINTER(_Credential), ctypes.c_uint32]
        cred_write.restype = ctypes.c_int
        cred_delete = library.CredDeleteW
        cred_delete.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32]
        cred_delete.restype = ctypes.c_int
        cred_free = library.CredFree
        cred_free.argtypes = [ctypes.c_void_p]
        cred_free.restype = None
        self._credential_cls = _Credential
        self._cred_read = cred_read
        self._cred_write = cred_write
        self._cred_delete = cred_delete
        self._cred_free = cred_free

    def _holder_type(self) -> object:
        return self._ctypes.POINTER(self._credential_cls)()

    def _credential_type(self) -> object:
        return self._credential_cls()

    def _current_user(self) -> str:
        import getpass

        return getpass.getuser()


def open_windows_native_port(
    *,
    operational_authorized: object = False,
    operational_authority: object = None,
) -> object:
    """Open the real Windows port only after authenticated operational authority."""

    from swingtrade.lane3a.gmail_custody import NativeLane3ACredentialPort

    bindings = WindowsAdvapi32Bindings(
        operational_authorized=operational_authorized,
        operational_authority=operational_authority,
    )
    return NativeLane3ACredentialPort(bindings)
