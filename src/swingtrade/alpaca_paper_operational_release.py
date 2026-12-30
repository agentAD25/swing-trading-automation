"""Signed PAPER operational release. A release identifier is not authority.

The existing campaign trust root signs and verifies one source-bound release.
This module does not create an attended session, read brokerage credentials,
or submit an order.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from getpass import getpass
from pathlib import Path
from typing import cast

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey

from swingtrade.alpaca_paper_campaign import authorize_campaign, publication_root
from swingtrade.alpaca_paper_evidence import (
    classify_final_writer_evidence,
    classify_release_consume_evidence,
    classify_runtime_evidence,
)
from swingtrade.alpaca_paper_grant import (
    PRODUCTION_PUBLIC_EXPONENT,
    PRODUCTION_PUBLIC_MODULUS,
    GrantError,
    program_data_directory,
    split_bundle,
    verify_pkcs1_sha256,
)
from swingtrade.alpaca_paper_lifecycle import (
    ACCEPTED_WRITER_BLOB,
    APPLICATION_DATABASE,
    APPLICATION_ROLE,
    CLUSTER_SYSTEM_IDENTIFIER,
    SCHEMA_REVISION,
    ApprovedOrder,
    ObservationSet,
    SessionFacts,
    economic_identity,
    installed_writer_blob,
    require_accepted_writer,
    require_prerequisites,
)
from swingtrade.alpaca_paper_m13_acceptance import checkout_identity
from swingtrade.alpaca_paper_order_sim import MAX_NOTIONAL, MAX_QTY, SYMBOL
from swingtrade.persistence import canonical_decimal

RELEASE_DECISION = "OPERATOR_LANE2_PAPER_ORDER_RELEASE_AUTHORIZED"
AUTHORIZED_POST = "POST https://paper-api.alpaca.markets/v2/orders"
RELEASE_DIRNAME = "lane2-paper-release"
BUNDLE_NAME = "operational-release.bundle"
ARCHIVE_DIRNAME = "archive"
INCOMING_NAME = "operational-release.incoming"
LOCK_NAME = "operational-release.lock"
MAX_RELEASE_HOURS = 2
_PUBLICATION_THREAD_LOCK = threading.Lock()
_REQUIRED = (
    "decision",
    "commit",
    "tree",
    "writer_blob",
    "final_writer_evidence",
    "release_consume_evidence",
    "runtime_app_role_evidence",
    "database",
    "role",
    "system_identifier",
    "revision",
    "account_id",
    "campaign_id",
    "instruction_id",
    "economic_digest",
    "quantity",
    "limit_price",
    "order_type",
    "time_in_force",
    "symbol",
    "side",
    "session_started_at",
    "expires_at",
    "revocation_generation",
    "authorized_operation",
    "track",
)


class ReleaseError(RuntimeError):
    """Reason code only."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def release_directory() -> Path:
    """Approved ProgramData directory for one signed operational release."""

    return program_data_directory() / "swing-trading" / RELEASE_DIRNAME


def canonical_release(fields: dict[str, object]) -> bytes:
    """Return the exact signed payload. Extra or missing fields are refused."""

    body: dict[str, object] = {}
    for name in _REQUIRED:
        if name not in fields:
            raise ReleaseError("RELEASE_BINDING_INCOMPLETE")
        body[name] = fields[name]
    if set(fields) - set(_REQUIRED):
        raise ReleaseError("RELEASE_BINDING_INCOMPLETE")
    return json.dumps(body, separators=(",", ":"), sort_keys=True).encode("utf-8")


def release_id_for(payload: bytes) -> str:
    """Stable release identity derived from the signed payload."""

    return hashlib.sha256(payload).hexdigest()


def prepare_release_fields(
    *,
    account_id: str,
    campaign_id: str,
    instruction_id: str,
    economic_digest: str,
    quantity: str,
    limit_price: str,
    order_type: str,
    time_in_force: str,
    symbol: str,
    side: str,
    session_started_at: str,
    expires_at: str,
    revocation_generation: int,
    track: str,
) -> dict[str, object]:
    """Bind current source and trusted evidence. Missing inputs stay refused."""

    identity = checkout_identity()
    if identity["status"] != "VERIFIED":
        raise ReleaseError("CHECKOUT_UNVERIFIED")
    require_accepted_writer()
    if classify_final_writer_evidence() != "EVIDENCE_BOUND":
        raise ReleaseError("POSTGRES_EVIDENCE_REQUIRED")
    if classify_release_consume_evidence() != "EVIDENCE_BOUND":
        raise ReleaseError("OPERATIONAL_RELEASE_REPLAY_UNCERTIFIED")
    if classify_runtime_evidence() != "EVIDENCE_BOUND":
        raise ReleaseError("RUNTIME_ROLE_UNCERTIFIED")
    if instruction_id == "" or account_id == "" or campaign_id == "":
        raise ReleaseError("RELEASE_BINDING_INCOMPLETE")
    if order_type == "MARKET":
        if limit_price != "" or side != "SELL":
            raise ReleaseError("LIMIT_PRICE_REJECTED")
    elif limit_price == "":
        raise ReleaseError("RELEASE_BINDING_INCOMPLETE")
    if session_started_at == "" or expires_at == "":
        raise ReleaseError("SESSION_UNATTESTED")
    return {
        "decision": RELEASE_DECISION,
        "commit": identity["commit"],
        "tree": identity["tree"],
        "writer_blob": installed_writer_blob(),
        "final_writer_evidence": "EVIDENCE_BOUND",
        "release_consume_evidence": "EVIDENCE_BOUND",
        "runtime_app_role_evidence": "EVIDENCE_BOUND",
        "database": APPLICATION_DATABASE,
        "role": APPLICATION_ROLE,
        "system_identifier": CLUSTER_SYSTEM_IDENTIFIER,
        "revision": SCHEMA_REVISION,
        "account_id": account_id,
        "campaign_id": campaign_id,
        "instruction_id": instruction_id,
        "economic_digest": economic_digest,
        "quantity": quantity,
        "limit_price": limit_price,
        "order_type": order_type,
        "time_in_force": time_in_force,
        "symbol": symbol,
        "side": side,
        "session_started_at": session_started_at,
        "expires_at": expires_at,
        "revocation_generation": revocation_generation,
        "authorized_operation": AUTHORIZED_POST,
        "track": track,
    }


def write_delegated_signed_release(
    fields: dict[str, object],
    destination: Path,
    *,
    consume_lookup: Callable[[str], bool] | None = None,
) -> str:
    """Sign one release with the delegated runtime key only."""

    from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey, RSAPublicNumbers
    from cryptography.hazmat.primitives.serialization import load_pem_private_key

    from swingtrade.alpaca_paper_delegated_signer import (
        sign_operational_release,
        verify_delegation,
    )
    from swingtrade.alpaca_paper_runtime_custody import read_delegated_signer_pem

    if PRODUCTION_PUBLIC_MODULUS is None:
        raise ReleaseError("CAMPAIGN_ANCHOR_ABSENT")
    payload = canonical_release(fields)
    root_public = RSAPublicNumbers(
        PRODUCTION_PUBLIC_EXPONENT, PRODUCTION_PUBLIC_MODULUS
    ).public_key()
    delegation_path = (
        Path.home()
        / "AppData"
        / "Local"
        / "swing-trading"
        / "lane2"
        / "replacement-root"
        / "delegation.json"
    )
    try:
        document = json.loads(delegation_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise ReleaseError("DELEGATED_SIGNER_UNAVAILABLE") from None
    if type(document) is not dict:
        raise ReleaseError("DELEGATED_SIGNER_UNAVAILABLE")
    try:
        verify_delegation(document, root_public)
        pem = read_delegated_signer_pem()
        key = load_pem_private_key(pem, password=None)
        pem = b""
    except GrantError as error:
        raise ReleaseError(error.reason) from None
    if not isinstance(key, RSAPrivateKey):
        raise ReleaseError("DELEGATED_SIGNER_MISMATCH")
    signature = sign_operational_release(key, payload, document, root_public)
    return _publish_release_bundle(
        destination,
        signature,
        payload,
        consume_lookup=consume_lookup,
    )


def write_signed_release(
    private_pem: bytes,
    passphrase: str,
    fields: dict[str, object],
    destination: Path,
    *,
    consume_lookup: Callable[[str], bool] | None = None,
) -> str:
    """Sign one release bundle. The private key never enters the repository."""

    if passphrase == "":
        raise ReleaseError("CREDENTIAL_EMPTY")
    if PRODUCTION_PUBLIC_MODULUS is None:
        raise ReleaseError("CAMPAIGN_ANCHOR_ABSENT")
    payload = canonical_release(fields)
    key = _load_key(private_pem, passphrase)
    signature = key.sign(payload, padding.PKCS1v15(), hashes.SHA256())
    if not verify_pkcs1_sha256(
        payload,
        signature,
        PRODUCTION_PUBLIC_MODULUS,
        PRODUCTION_PUBLIC_EXPONENT,
    ):
        raise ReleaseError("OPERATIONAL_RELEASE_UNVERIFIED")
    return _publish_release_bundle(
        destination,
        signature,
        payload,
        consume_lookup=consume_lookup,
    )


def load_published_release() -> tuple[dict[str, object], str]:
    """Load and signature-check the published operational release."""

    if PRODUCTION_PUBLIC_MODULUS is None:
        raise GrantError("CAMPAIGN_ANCHOR_ABSENT")
    destination = release_directory()
    if destination.is_dir():
        try:
            with _publication_lock(destination):
                _recover_publication(destination)
        except ReleaseError as error:
            raise GrantError(error.reason) from None
    path = destination / BUNDLE_NAME
    if path.is_symlink() or not path.is_file():
        raise GrantError("OPERATIONAL_RELEASE_ABSENT")
    fields, release_id, _raw = _inspect_bundle(path)
    return fields, release_id


def archived_release_path(release_id: str, destination: Path | None = None) -> Path:
    """Return the archive path for one preserved historical release."""

    root = release_directory() if destination is None else destination
    return root / ARCHIVE_DIRNAME / f"{release_id}.bundle"


def load_archived_release(release_id: str) -> tuple[dict[str, object], str]:
    """Load one archived signed release as reconciliation evidence only."""

    path = archived_release_path(release_id)
    fields, bound_id, _raw = _inspect_bundle(path)
    return fields, bound_id


def find_signed_release_for_instruction(
    instruction_id: str,
) -> tuple[dict[str, object], str] | None:
    """Find a published or archived signed release. Expiry is not renewal."""

    try:
        fields, release_id = load_published_release()
    except GrantError:
        fields, release_id = {}, ""
    if str(fields.get("instruction_id", "")) == instruction_id:
        return fields, release_id
    archive_dir = release_directory() / ARCHIVE_DIRNAME
    if not archive_dir.is_dir():
        return None
    for path in sorted(archive_dir.glob("*.bundle")):
        archived_fields, archived_id, _raw = _inspect_bundle(path)
        if str(archived_fields.get("instruction_id", "")) == instruction_id:
            return archived_fields, archived_id
    return None


def verify_signed_operational_release(
    order: ApprovedOrder,
    session: SessionFacts,
    observed: ObservationSet,
    *,
    now: datetime,
    release_id: str = "",
) -> str:
    """Verify the published signed release against current source and economics."""

    try:
        fields, bound_id = load_published_release()
    except GrantError as error:
        return error.reason
    if release_id and release_id != bound_id:
        return "OPERATIONAL_RELEASE_UNVERIFIED"
    identity = checkout_identity()
    if identity["status"] != "VERIFIED":
        return "CHECKOUT_UNVERIFIED"
    if fields.get("decision") != RELEASE_DECISION:
        return "OPERATIONAL_RELEASE_UNVERIFIED"
    if fields.get("commit") != identity["commit"] or fields.get("tree") != identity["tree"]:
        return "SOURCE_INTEGRITY_MISMATCH"
    if fields.get("writer_blob") != ACCEPTED_WRITER_BLOB:
        return "WRITER_IDENTITY_MISMATCH"
    if fields.get("authorized_operation") != AUTHORIZED_POST:
        return "ROUTE_DENIED"
    if fields.get("database") != APPLICATION_DATABASE or fields.get("role") != APPLICATION_ROLE:
        return "OTHER_DATABASE_EVIDENCE"
    if fields.get("system_identifier") != CLUSTER_SYSTEM_IDENTIFIER:
        return "CLUSTER_IDENTITY_MISMATCH"
    if fields.get("revision") != SCHEMA_REVISION:
        return "SCHEMA_REVISION_MISMATCH"
    if (
        fields.get("final_writer_evidence") != "EVIDENCE_BOUND"
        or classify_final_writer_evidence() != "EVIDENCE_BOUND"
    ):
        return "POSTGRES_EVIDENCE_REQUIRED"
    if (
        fields.get("release_consume_evidence") != "EVIDENCE_BOUND"
        or classify_release_consume_evidence() != "EVIDENCE_BOUND"
    ):
        return "OPERATIONAL_RELEASE_REPLAY_UNCERTIFIED"
    if (
        fields.get("runtime_app_role_evidence") != "EVIDENCE_BOUND"
        or classify_runtime_evidence() != "EVIDENCE_BOUND"
    ):
        return "RUNTIME_ROLE_UNCERTIFIED"
    try:
        require_accepted_writer()
        require_prerequisites(order, session, observed, now=now)
        grant = authorize_campaign()
    except GrantError as error:
        return error.reason
    if fields.get("account_id") != order.account_id or fields.get("account_id") != grant.account_id:
        return "ACCOUNT_MISMATCH"
    if fields.get("campaign_id") != order.campaign_id:
        return "RELEASE_CAMPAIGN_MISMATCH"
    if fields.get("instruction_id") != order.instruction_id:
        return "RELEASE_INSTRUCTION_MISMATCH"
    if fields.get("economic_digest") != economic_identity(order):
        return "RELEASE_ECONOMICS_MISMATCH"
    if fields.get("symbol") != SYMBOL or order.symbol != SYMBOL:
        return "UNSUPPORTED_SYMBOL"
    if fields.get("side") != order.side or order.side not in {"BUY", "SELL"}:
        return "ECONOMIC_BOUNDARY_REJECTED"
    if order.side == "SELL":
        from swingtrade.alpaca_paper_close_only import (
            load_attended_close_grant,
            require_attended_close_authority,
        )

        try:
            grant_close = load_attended_close_grant(now=now)
            require_attended_close_authority(
                attended=True,
                instruction_id=order.instruction_id,
                parent_instruction_id=str(grant_close.get("parent_instruction_id") or ""),
                account_id=order.account_id,
                campaign_id=order.campaign_id,
                now=now,
                order_type=order.order_type,
            )
        except GrantError as error:
            return error.reason
    if fields.get("quantity") != canonical_decimal(MAX_QTY):
        return "QUANTITY_REJECTED"
    if fields.get("time_in_force") != "DAY" or fields.get("order_type") != order.order_type:
        return "ECONOMIC_BOUNDARY_REJECTED"
    if order.order_type == "MARKET":
        if str(fields.get("limit_price") or "") != "" or order.limit_price is not None:
            return "LIMIT_PRICE_REJECTED"
        if order.side != "SELL":
            return "MARKET_BUY_DENIED"
    elif order.order_type == "LIMIT":
        try:
            limit = Decimal(str(fields.get("limit_price")))
        except (InvalidOperation, ValueError):
            return "LIMIT_PRICE_REJECTED"
        if limit != order.limit_price or limit * MAX_QTY > MAX_NOTIONAL:
            return "LIMIT_PRICE_REJECTED"
    else:
        return "ECONOMIC_BOUNDARY_REJECTED"
    if fields.get("revocation_generation") != grant.generation:
        return "GRANT_REVOKED"
    started = _moment(str(fields.get("session_started_at")))
    expires = _moment(str(fields.get("expires_at")))
    if started is None or expires is None:
        return "SESSION_UNATTESTED"
    if started != session.started_at:
        return "SESSION_UNATTESTED"
    if now >= expires or expires - started > timedelta(hours=MAX_RELEASE_HOURS):
        return "OPERATIONAL_RELEASE_EXPIRED"
    if fields.get("track") not in {"DIRECT_AAPL", "STATSEDGE", "A", "B", "C", "CLOSE"}:
        return "TRACK_SELECTION_REQUIRED"
    return "OPERATIONAL_RELEASE_VERIFIED"


def collect_attended_release_fields(
    *,
    limit_price: str,
    instruction_id: str,
    track: str,
    order_type: str = "LIMIT",
) -> dict[str, object]:
    """Build unsigned release fields from the live campaign and attended session."""

    from swingtrade.alpaca_paper_campaign import _session_start
    from swingtrade.alpaca_paper_lifecycle import (
        approved_test_order,
        consume_executable_statsedge,
    )

    grant = authorize_campaign()
    started = _session_start(publication_root())
    expires = started + timedelta(hours=MAX_RELEASE_HOURS)
    session_id = started.strftime("%Y-%m-%dT%H:%M:%SZ")
    price: Decimal | None
    if order_type == "MARKET":
        if track not in {"C", "CLOSE"} or limit_price != "":
            raise ReleaseError("ORDER_TYPE_REJECTED")
        price = None
    else:
        try:
            price = Decimal(limit_price)
        except (InvalidOperation, ValueError):
            raise ReleaseError("LIMIT_PRICE_REJECTED") from None
    if track in {"STATSEDGE", "B"}:
        from swingtrade.alpaca_paper_statsedge_consumer import (
            load_statsedge_for_public_cli,
        )

        try:
            instruction = load_statsedge_for_public_cli()
        except GrantError as error:
            raise ReleaseError(error.reason) from None
        if instruction is None:
            raise ReleaseError("STATSEDGE_EXECUTABLE_HANDOFF_ABSENT")
        if instruction.instruction_id != instruction_id:
            raise ReleaseError("RELEASE_INSTRUCTION_MISMATCH")
        try:
            order = consume_executable_statsedge(
                instruction,
                campaign_id=grant.grant_id,
                account_id=grant.account_id,
                session_id=session_id,
            )
        except GrantError as error:
            raise ReleaseError(error.reason) from None
        if order.limit_price != price:
            raise ReleaseError("LIMIT_PRICE_REJECTED")
    else:
        side = "SELL" if track in {"C", "CLOSE"} else "BUY"
        order = approved_test_order(
            limit_price=price,
            campaign_id=grant.grant_id,
            account_id=grant.account_id,
            session_id=session_id,
            instruction_id=instruction_id,
            side=side,
            order_type=order_type,
        )
    fields = prepare_release_fields(
        account_id=grant.account_id,
        campaign_id=grant.grant_id,
        instruction_id=instruction_id,
        economic_digest=economic_identity(order),
        quantity=canonical_decimal(MAX_QTY),
        limit_price="" if price is None else canonical_decimal(price),
        order_type=order_type,
        time_in_force="DAY",
        symbol=SYMBOL,
        side=order.side,
        session_started_at=started.strftime("%Y-%m-%dT%H:%M:%SZ"),
        expires_at=expires.strftime("%Y-%m-%dT%H:%M:%SZ"),
        revocation_generation=grant.generation,
        track="DIRECT_AAPL" if track in {"C", "CLOSE"} else track,
    )
    return fields


def _publish_release_bundle(
    destination: Path,
    signature: bytes,
    payload: bytes,
    *,
    consume_lookup: Callable[[str], bool] | None,
) -> str:
    """Publish one signed release, archiving only expired or consumed predecessors."""

    destination.mkdir(parents=True, exist_ok=True)
    fields = _fields_from_payload(payload)
    instruction_id = str(fields.get("instruction_id", ""))
    release_id = release_id_for(payload)
    blob = b"SWTG1\n" + signature.hex().encode("ascii") + b"\n" + payload
    with _publication_lock(destination):
        _recover_publication(destination)
        _refuse_reused_identity(destination, instruction_id, release_id)
        published = destination / BUNDLE_NAME
        if published.exists() or published.is_symlink():
            _retire_published_release(destination, consume_lookup=consume_lookup)
        incoming = destination / INCOMING_NAME
        if incoming.exists() or incoming.is_symlink():
            raise ReleaseError("PUBLICATION_INCOMPLETE")
        incoming.write_bytes(blob)
        os.replace(incoming, published)
    return release_id


def _retire_published_release(
    destination: Path,
    *,
    consume_lookup: Callable[[str], bool] | None,
) -> None:
    """Archive an expired or consumed published release. Never delete its bytes."""

    published = destination / BUNDLE_NAME
    fields, release_id, raw = _inspect_bundle_for_release(published)
    expires = _moment(str(fields.get("expires_at", "")))
    if expires is None:
        raise ReleaseError("OPERATIONAL_RELEASE_UNVERIFIED")
    expired = datetime.now(UTC) >= expires
    consumed = False
    if not expired:
        consumed = _published_release_consumed(
            release_id,
            destination,
            consume_lookup,
        )
    if not expired and not consumed:
        raise ReleaseError("BUNDLE_EXISTS")
    archive_dir = destination / ARCHIVE_DIRNAME
    archive_dir.mkdir(parents=True, exist_ok=True)
    archived = archive_dir / f"{release_id}.bundle"
    if archived.is_symlink():
        raise ReleaseError("PATH_SUBSTITUTE")
    if archived.exists():
        if archived.read_bytes() != raw:
            raise ReleaseError("ARCHIVE_CONFLICT")
        published.unlink()
        return
    os.replace(published, archived)
    if archived.read_bytes() != raw:
        raise ReleaseError("ARCHIVE_CONFLICT")


def _refuse_reused_identity(destination: Path, instruction_id: str, release_id: str) -> None:
    """Refuse a repeated instruction identity or a reused release identity."""

    if instruction_id == "":
        raise ReleaseError("RELEASE_BINDING_INCOMPLETE")
    published = destination / BUNDLE_NAME
    if published.is_file() and not published.is_symlink():
        fields, bound_id, _raw = _inspect_bundle_for_release(published)
        if bound_id == release_id:
            raise ReleaseError("RELEASE_REUSE")
        if str(fields.get("instruction_id", "")) == instruction_id:
            raise ReleaseError("RELEASE_INSTRUCTION_REUSE")
    archive_dir = destination / ARCHIVE_DIRNAME
    if not archive_dir.is_dir():
        return
    for path in sorted(archive_dir.glob("*.bundle")):
        fields, bound_id, _raw = _inspect_bundle_for_release(path)
        if bound_id == release_id or path.stem == release_id:
            raise ReleaseError("RELEASE_REUSE")
        if str(fields.get("instruction_id", "")) == instruction_id:
            raise ReleaseError("RELEASE_INSTRUCTION_REUSE")


def _published_release_consumed(
    release_id: str,
    destination: Path,
    consume_lookup: Callable[[str], bool] | None,
) -> bool:
    """Return whether the published release is durably consumed."""

    if consume_lookup is not None:
        return consume_lookup(release_id) is True
    if not _is_production_release_directory(destination):
        return False
    return _durable_release_consumed(release_id)


def _durable_release_consumed(release_id: str) -> bool:
    """Read consume-once state. Unknown status fails closed."""

    from swingtrade.alpaca_paper_release_consume import load_release
    from swingtrade.alpaca_paper_runtime_db import (
        close_runtime_application_connection,
        open_runtime_application_connection,
    )

    connection: object | None = None
    try:
        connection = open_runtime_application_connection()
        return load_release(connection, release_id) is not None
    except Exception:
        raise ReleaseError("RELEASE_CONSUME_STATUS_UNKNOWN") from None
    finally:
        if connection is not None:
            close_runtime_application_connection(connection)


def _is_production_release_directory(destination: Path) -> bool:
    try:
        production = program_data_directory() / "swing-trading" / RELEASE_DIRNAME
        return str(destination.resolve()) == str(production.resolve())
    except OSError:
        return False


def _recover_publication(destination: Path) -> None:
    """Complete or refuse a partial publication after restart."""

    published = destination / BUNDLE_NAME
    incoming = destination / INCOMING_NAME
    if incoming.is_symlink() or published.is_symlink():
        raise ReleaseError("PATH_SUBSTITUTE")
    if published.is_file() and incoming.exists():
        _inspect_bundle_for_release(published)
        incoming.unlink()
        return
    if not published.exists() and incoming.is_file():
        _inspect_bundle_for_release(incoming)
        os.replace(incoming, published)


class _publication_lock:
    """Exclusive publication lock. The lock is released when the process exits."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.fd: int | None = None
        self._thread_locked = False

    def __enter__(self) -> _publication_lock:
        _PUBLICATION_THREAD_LOCK.acquire()
        self._thread_locked = True
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            path = self.directory / LOCK_NAME
            self.fd = os.open(str(path), os.O_CREAT | os.O_RDWR)
            if os.fstat(self.fd).st_size < 1:
                os.write(self.fd, b"\0")
            os.lseek(self.fd, 0, os.SEEK_SET)
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(self.fd, msvcrt.LK_LOCK, 1)
            else:
                import fcntl

                fcntl.flock(self.fd, fcntl.LOCK_EX)
        except OSError:
            if self.fd is not None:
                os.close(self.fd)
                self.fd = None
            if self._thread_locked:
                _PUBLICATION_THREAD_LOCK.release()
                self._thread_locked = False
            raise ReleaseError("PUBLICATION_IN_PROGRESS") from None
        return self

    def __exit__(self, *_exc: object) -> None:
        try:
            if self.fd is not None:
                os.lseek(self.fd, 0, os.SEEK_SET)
                if sys.platform == "win32":
                    import msvcrt

                    msvcrt.locking(self.fd, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(self.fd, fcntl.LOCK_UN)
                os.close(self.fd)
                self.fd = None
        finally:
            if self._thread_locked:
                _PUBLICATION_THREAD_LOCK.release()
                self._thread_locked = False


def _inspect_bundle(path: Path) -> tuple[dict[str, object], str, bytes]:
    """Signature-check one bundle. Load callers receive GrantError."""

    try:
        return _inspect_bundle_for_release(path)
    except ReleaseError as error:
        raise GrantError(error.reason) from None


def _inspect_bundle_for_release(path: Path) -> tuple[dict[str, object], str, bytes]:
    if path.is_symlink() or not path.is_file():
        raise ReleaseError("OPERATIONAL_RELEASE_UNVERIFIED")
    try:
        raw = path.read_bytes()
        payload, signature = split_bundle(raw)
    except (OSError, GrantError):
        raise ReleaseError("OPERATIONAL_RELEASE_UNVERIFIED") from None
    if not _release_signature_verified(payload, signature):
        raise ReleaseError("OPERATIONAL_RELEASE_UNVERIFIED")
    fields = _fields_from_payload(payload)
    return fields, release_id_for(payload), raw


def _fields_from_payload(payload: bytes) -> dict[str, object]:
    try:
        parsed = json.loads(payload.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        raise ReleaseError("OPERATIONAL_RELEASE_UNVERIFIED") from None
    if type(parsed) is not dict:
        raise ReleaseError("OPERATIONAL_RELEASE_UNVERIFIED")
    fields = cast(dict[str, object], parsed)
    try:
        canonical = canonical_release(fields)
    except ReleaseError:
        raise ReleaseError("OPERATIONAL_RELEASE_UNVERIFIED") from None
    if canonical != payload:
        raise ReleaseError("OPERATIONAL_RELEASE_UNVERIFIED")
    return fields


def _release_signature_verified(payload: bytes, signature: bytes) -> bool:
    """Accept a root signature or a currently delegated operational signature."""

    if PRODUCTION_PUBLIC_MODULUS is None:
        return False
    if verify_pkcs1_sha256(
        payload,
        signature,
        PRODUCTION_PUBLIC_MODULUS,
        PRODUCTION_PUBLIC_EXPONENT,
    ):
        return True
    try:
        from cryptography.hazmat.primitives.asymmetric.rsa import (
            RSAPrivateKey,
            RSAPublicNumbers,
        )
        from cryptography.hazmat.primitives.serialization import load_pem_private_key

        from swingtrade.alpaca_paper_delegated_signer import verify_delegation
        from swingtrade.alpaca_paper_runtime_custody import read_delegated_signer_pem

        root_public = RSAPublicNumbers(
            PRODUCTION_PUBLIC_EXPONENT, PRODUCTION_PUBLIC_MODULUS
        ).public_key()
        delegation_path = (
            Path.home()
            / "AppData"
            / "Local"
            / "swing-trading"
            / "lane2"
            / "replacement-root"
            / "delegation.json"
        )
        document = json.loads(delegation_path.read_text(encoding="utf-8"))
        if type(document) is not dict:
            return False
        verify_delegation(document, root_public)
        pem = read_delegated_signer_pem()
        key = load_pem_private_key(pem, password=None)
        pem = b""
        if not isinstance(key, RSAPrivateKey):
            return False
        public = key.public_key()
        public.verify(signature, payload, padding.PKCS1v15(), hashes.SHA256())
    except (
        OSError,
        UnicodeError,
        json.JSONDecodeError,
        ValueError,
        TypeError,
        GrantError,
        InvalidSignature,
    ):
        return False
    return True


def _moment(value: str) -> datetime | None:
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC)


def _signing_passphrase() -> str:
    """Read the signing passphrase from custody or one attended prompt."""

    try:
        from swingtrade.alpaca_paper_runtime_custody import (
            read_signing_passphrase_for_enrollment_check,
        )

        custodied = read_signing_passphrase_for_enrollment_check()
        if custodied != "":
            return custodied
    except GrantError:
        if os.environ.get("LANE2_UNATTENDED_RUNTIME") == "1":
            raise ReleaseError("CREDENTIAL_UNAVAILABLE") from None
    if os.environ.get("LANE2_UNATTENDED_RUNTIME") == "1":
        raise ReleaseError("CREDENTIAL_UNAVAILABLE")
    return getpass("RSA Signing Key Password: ")


def _load_key(private_pem: bytes, passphrase: str) -> RSAPrivateKey:
    from swingtrade.alpaca_paper_key_load import load_rsa_signing_key, require_public_match

    try:
        key = load_rsa_signing_key(private_pem, passphrase)
        if PRODUCTION_PUBLIC_MODULUS is None:
            raise ReleaseError("CAMPAIGN_ANCHOR_ABSENT")
        require_public_match(key, PRODUCTION_PUBLIC_MODULUS, PRODUCTION_PUBLIC_EXPONENT)
    except GrantError as error:
        raise ReleaseError(error.reason) from None
    return key


def main() -> None:
    """Prepare, sign, or verify. Missing economic inputs stay refused."""

    import argparse

    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("prepare")
    prepare.add_argument("--limit-price", default="")
    prepare.add_argument("--instruction-id", required=True)
    prepare.add_argument("--track", required=True)
    prepare.add_argument("--order-type", default="LIMIT")
    prepare.add_argument("--output", type=Path, required=True)
    sign = commands.add_parser("sign")
    sign.add_argument("--private-key", type=Path, required=True)
    sign.add_argument("--fields", type=Path, required=True)
    sign.add_argument("--output", type=Path, required=True)
    commands.add_parser("verify")
    args = parser.parse_args()
    if args.command == "prepare":
        fields = collect_attended_release_fields(
            limit_price=args.limit_price,
            instruction_id=args.instruction_id,
            track=args.track,
            order_type=args.order_type,
        )
        args.output.write_bytes(canonical_release(fields) + b"\n")
        print("OPERATIONAL_RELEASE_FIELDS_PREPARED")
        return
    if args.command == "sign":
        raw = json.loads(args.fields.read_text(encoding="utf-8"))
        if type(raw) is not dict:
            raise ReleaseError("RELEASE_BINDING_INCOMPLETE")
        passphrase = _signing_passphrase()
        release_id = write_signed_release(
            args.private_key.read_bytes(),
            passphrase,
            cast(dict[str, object], raw),
            args.output,
        )
        print("OPERATIONAL_RELEASE_SIGNED")
        print(release_id)
        return
    fields, release_id = load_published_release()
    print("OPERATIONAL_RELEASE_SIGNATURE_VERIFIED")
    print(release_id)
    print(str(fields["instruction_id"]))


if __name__ == "__main__":
    main()
