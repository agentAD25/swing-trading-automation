"""Lane 3A Windows Credential Manager custody. Production StatsEdge is isolated."""

from __future__ import annotations

import sys
from typing import Protocol

from swingtrade.gmail_credential.identity import (
    CANONICAL_TARGET,
    CRED_PERSIST_LOCAL_MACHINE,
    CRED_TYPE_GENERIC,
    persistence_code,
)
from swingtrade.gmail_credential.secret import SyntheticSecret, _material_of
from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.gmail_grant import LANE3A_CUSTODY_TARGET

_MAX_SECRET = 4096


class CredentialPort(Protocol):
    def session_block(self) -> str | None: ...

    def contains(self) -> bool: ...

    def create(self, material: bytes, persist: int) -> str: ...

    def replace(self, material: bytes, persist: int) -> str: ...

    def delete(self) -> str: ...

    def read(self) -> tuple[int, object, object] | str: ...

    def release(self, allocation_id: int | None) -> None: ...


def classify_lane3a_target(target: object) -> str:
    if type(target) is not str or target == "":
        return "rejected"
    if target == CANONICAL_TARGET or target.casefold() == CANONICAL_TARGET.casefold():
        return "production_isolated"
    if target == LANE3A_CUSTODY_TARGET:
        return "canonical"
    if target.casefold() == LANE3A_CUSTODY_TARGET.casefold():
        return "case_variant"
    return "rejected"


class Lane3ACredentialView:
    """Retrieved material. ``repr`` never includes the bytes."""

    __slots__ = ("_material", "persist", "target")

    def __init__(self, material: bytes, persist: int) -> None:
        self._material = material
        self.target = LANE3A_CUSTODY_TARGET
        self.persist = persist

    def __repr__(self) -> str:
        return "Lane3ACredentialView(redacted)"

    def __str__(self) -> str:
        return "Lane3ACredentialView(redacted)"

    def material(self) -> bytes:
        return self._material


class MockLane3ACredentialPort:
    """In-process fake vault for the Lane 3A target. It never calls Windows."""

    def __init__(self) -> None:
        self._row: tuple[bytes, int] | None = None
        self._live: dict[int, int] = {}
        self._next_alloc = 1
        self.session_fault: str | None = None
        self.operation_fault: str | None = None
        self.create_attempts = 0
        self.replace_attempts = 0
        self.read_attempts = 0
        self.release_count = 0
        self.native_calls = 0

    def session_block(self) -> str | None:
        return self.session_fault

    def contains(self) -> bool:
        return self._row is not None

    def create(self, material: bytes, persist: int) -> str:
        self.create_attempts += 1
        if self._row is not None:
            return "collision"
        fault = self._take_fault()
        if fault == "ambiguous_write":
            self._row = (bytes(material), persist)
            return "ambiguous_write"
        if fault == "interrupted_write":
            return "interrupted_write"
        if fault is not None:
            return fault
        self._row = (bytes(material), persist)
        return "stored"

    def replace(self, material: bytes, persist: int) -> str:
        self.replace_attempts += 1
        if self._row is None:
            return "missing"
        fault = self._take_fault()
        if fault is not None:
            return fault
        self._row = (bytes(material), persist)
        return "replaced"

    def delete(self) -> str:
        if self._row is None:
            return "missing"
        self._row = None
        return "deleted"

    def read(self) -> tuple[int, object, object] | str:
        self.read_attempts += 1
        fault = self._take_fault()
        if fault is not None:
            return fault
        if self._row is None:
            return "missing"
        alloc_id = self._next_alloc
        self._next_alloc += 1
        self._live[alloc_id] = 1
        material, persist = self._row
        return (alloc_id, bytes(material), persist)

    def release(self, allocation_id: int | None) -> None:
        if allocation_id is None:
            return
        self._live.pop(allocation_id, None)
        self.release_count += 1

    def live_allocation_count(self) -> int:
        return len(self._live)

    def _take_fault(self) -> str | None:
        fault = self.operation_fault
        self.operation_fault = None
        return fault


class NativeLane3ACredentialPort:
    """Windows Credential Manager port for the Lane 3A target only."""

    def __init__(self, bindings: object | None = None) -> None:
        if bindings is None:
            if sys.platform != "win32":
                raise TradeCompletionRejected("UNSUPPORTED_OS")
            raise TradeCompletionRejected("NATIVE_CUSTODY_UNAUTHORIZED")
        self._bindings = bindings
        self.native_calls = 0

    def session_block(self) -> str | None:
        if sys.platform != "win32" and not hasattr(self._bindings, "cred_read"):
            return "unsupported_os"
        return None

    def contains(self) -> bool:
        outcome = self.read()
        if type(outcome) is tuple:
            self.release(outcome[0] if type(outcome[0]) is int else None)
            return True
        return False

    def create(self, material: bytes, persist: int) -> str:
        if self.contains():
            return "collision"
        return self._write(material, persist, create_only=True)

    def replace(self, material: bytes, persist: int) -> str:
        if not self.contains():
            return "missing"
        return self._write(material, persist, create_only=False)

    def delete(self) -> str:
        self.native_calls += 1
        bindings = self._require_bindings()
        deleter = getattr(bindings, "cred_delete", None)
        if not callable(deleter):
            return "native_api_failure"
        if deleter(LANE3A_CUSTODY_TARGET) is not True:
            return "native_api_failure"
        return "deleted"

    def read(self) -> tuple[int, object, object] | str:
        self.native_calls += 1
        bindings = self._require_bindings()
        reader = getattr(bindings, "cred_read", None)
        copier = getattr(bindings, "copy_blob", None)
        freer = getattr(bindings, "cred_free", None)
        if not callable(reader) or not callable(copier) or not callable(freer):
            return "native_api_failure"
        pointer: list[object] = [None]
        outcome: tuple[int, object, object] | str = "native_api_failure"
        try:
            if reader(LANE3A_CUSTODY_TARGET, pointer) is not True:
                outcome = "missing"
            else:
                blob, persist, cred_type, user_ok = copier(pointer)
                if user_ok is not True:
                    outcome = "incorrect_windows_user"
                elif cred_type != CRED_TYPE_GENERIC:
                    outcome = "fail_closed"
                else:
                    outcome = (1, blob, persist)
        except TradeCompletionRejected:
            raise
        except Exception:
            outcome = "native_api_failure"
        try:
            if pointer[0] is not None:
                freer(pointer)
        except Exception:
            return "credential_free_failure"
        return outcome

    def release(self, allocation_id: int | None) -> None:
        del allocation_id

    def _write(self, material: bytes, persist: int, *, create_only: bool) -> str:
        self.native_calls += 1
        bindings = self._require_bindings()
        writer = getattr(bindings, "cred_write", None)
        if not callable(writer):
            return "native_api_failure"
        try:
            wrote = writer(LANE3A_CUSTODY_TARGET, material, persist, CRED_TYPE_GENERIC)
        except Exception:
            return "ambiguous_write"
        if wrote is not True:
            return "failed_storage"
        if create_only and not self.contains():
            return "ambiguous_write"
        return "stored" if create_only else "replaced"

    def _require_bindings(self) -> object:
        if self._bindings is None:
            raise TradeCompletionRejected("NATIVE_CUSTODY_UNAUTHORIZED")
        return self._bindings


class Lane3ACredentialAdapter:
    """Store and retrieve one Lane 3A refresh token. Production target is refused."""

    def __init__(self, port: object) -> None:
        if not hasattr(port, "create") or not hasattr(port, "read"):
            raise TradeCompletionRejected("CUSTODY_PORT_REQUIRED")
        self._port: CredentialPort = port  # type: ignore[assignment]

    def __repr__(self) -> str:
        return "Lane3ACredentialAdapter(redacted)"

    def store(
        self,
        secret: object,
        *,
        target: str = LANE3A_CUSTODY_TARGET,
        persist: int = CRED_PERSIST_LOCAL_MACHINE,
        windows_user: object | None = None,
    ) -> None:
        material = self._boundary(secret, target=target, persist=persist, windows_user=windows_user)
        self._require_session()
        if self._port.contains():
            raise TradeCompletionRejected("collision")
        status = self._port.create(material, persist)
        self._finish_write(status, "stored", material, persist)

    def retrieve(
        self,
        *,
        target: str = LANE3A_CUSTODY_TARGET,
        windows_user: object | None = None,
    ) -> Lane3ACredentialView:
        self._reject_target(target, windows_user)
        self._require_session()
        return self._read_view()

    def replace(
        self,
        secret: object,
        *,
        target: str = LANE3A_CUSTODY_TARGET,
        persist: int = CRED_PERSIST_LOCAL_MACHINE,
        windows_user: object | None = None,
        renewal_authorized: bool = False,
    ) -> None:
        if renewal_authorized is not True:
            raise TradeCompletionRejected("REPLACEMENT_UNAUTHORIZED")
        material = self._boundary(secret, target=target, persist=persist, windows_user=windows_user)
        self._require_session()
        if not self._port.contains():
            raise TradeCompletionRejected("missing")
        status = self._port.replace(material, persist)
        self._finish_write(status, "replaced", material, persist)

    def delete(
        self,
        *,
        target: str = LANE3A_CUSTODY_TARGET,
        windows_user: object | None = None,
        rollback_authorized: bool = False,
    ) -> None:
        if rollback_authorized is not True:
            raise TradeCompletionRejected("ROLLBACK_UNAUTHORIZED")
        self._reject_target(target, windows_user)
        self._require_session()
        status = self._port.delete()
        if status != "deleted":
            raise TradeCompletionRejected(status)

    def present(self) -> bool:
        self._require_session()
        present = self._port.contains()
        return present is True

    def _boundary(
        self,
        secret: object,
        *,
        target: str,
        persist: int,
        windows_user: object | None,
    ) -> bytes:
        self._reject_target(target, windows_user)
        persist_error = persistence_code(persist)
        if persist_error is not None:
            raise TradeCompletionRejected(persist_error)
        if type(secret) is SyntheticSecret:
            material = _material_of(secret)
        elif type(secret) is bytes:
            material = secret
        else:
            raise TradeCompletionRejected("non_synthetic_input")
        if material == b"" or len(material) > _MAX_SECRET:
            raise TradeCompletionRejected("fail_closed")
        if any(byte < 33 or byte > 126 for byte in material):
            raise TradeCompletionRejected("fail_closed")
        return material

    def _reject_target(self, target: str, windows_user: object | None) -> None:
        if windows_user is not None:
            raise TradeCompletionRejected("alternate_user_rejected")
        kind = classify_lane3a_target(target)
        if kind == "production_isolated":
            raise TradeCompletionRejected("PRODUCTION_CUSTODY_REUSE_DENIED")
        if kind == "case_variant":
            raise TradeCompletionRejected("non_canonical_target")
        if kind != "canonical":
            raise TradeCompletionRejected("target_rejected")

    def _require_session(self) -> None:
        fault = self._port.session_block()
        if fault is not None:
            raise TradeCompletionRejected(fault)

    def _finish_write(self, status: str, success: str, material: bytes, persist: int) -> None:
        if status == success and self._stored_matches(material, persist):
            return
        if status in {"ambiguous_write", "interrupted_write"}:
            self._reconcile()
            raise TradeCompletionRejected(status)
        raise TradeCompletionRejected(status if status != success else "fail_closed")

    def _stored_matches(self, material: bytes, persist: int) -> bool:
        allocation_id: int | None = None
        try:
            outcome = self._port.read()
            if type(outcome) is not tuple or len(outcome) != 3:
                return False
            raw_id, stored, stored_persist = outcome
            if type(raw_id) is int:
                allocation_id = raw_id
            return stored == material and stored_persist == persist
        finally:
            self._port.release(allocation_id)

    def _reconcile(self) -> None:
        allocation_id: int | None = None
        try:
            outcome = self._port.read()
            if type(outcome) is tuple and type(outcome[0]) is int:
                allocation_id = outcome[0]
        finally:
            self._port.release(allocation_id)

    def _read_view(self) -> Lane3ACredentialView:
        allocation_id: int | None = None
        try:
            outcome = self._port.read()
            if type(outcome) is str:
                raise TradeCompletionRejected(outcome)
            if type(outcome) is not tuple or len(outcome) != 3:
                raise TradeCompletionRejected("fail_closed")
            raw_id, material, persist = outcome
            if type(raw_id) is int:
                allocation_id = raw_id
            persist_error = persistence_code(persist)
            if persist_error is not None:
                raise TradeCompletionRejected(persist_error)
            if type(material) is not bytes or material == b"":
                raise TradeCompletionRejected("fail_closed")
            if type(persist) is not int:
                raise TradeCompletionRejected("fail_closed")
            return Lane3ACredentialView(material, persist)
        finally:
            self._port.release(allocation_id)
