"""Operator-local PostgreSQL signing-key provisioning. Not production authority."""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import subprocess
from collections.abc import Callable
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import (
    BestAvailableEncryption,
    Encoding,
    PrivateFormat,
)

from migrations_dev.plan import (
    ALPACA_PUBLIC_MODULUS,
    TRUST_ANCHOR_MODULUS,
    approach_b_pin_problem,
    trust_anchor_fingerprint,
)

DISPOSABLE_TEST_FIXTURE = "DISPOSABLE_TEST_FIXTURE"
PRODUCTION_CUSTODY = Path(r"D:\SwingTrade\operator-custody\pg-dev-schema")
KEY_NAME = "pg-dev-schema.pk8"
PACKET_NAME = "public-approval-packet.json"
CURSOR_ENV = (
    "CURSOR_AGENT",
    "CURSOR_SESSION",
    "CURSOR_TRACE_ID",
    "CURSOR_WORKSPACE",
    "COMPOSER_SESSION_ID",
)
FORBIDDEN_MARKERS = (
    "swing-trading-automation",
    "onedrive",
    "dropbox",
    "google drive",
    "\\postgresql16\\data",
    "\\.cursor\\",
    "\\appdata\\roaming\\cursor",
    "\\lane4-",
)
OS_PRINCIPALS = ("NT AUTHORITY\\SYSTEM", "BUILTIN\\Administrators")


def independent_fingerprint(modulus: int, exponent: int) -> str:
    size = (modulus.bit_length() + 7) // 8
    material = modulus.to_bytes(size, "big") + exponent.to_bytes(4, "big")
    return hashlib.sha256(material).hexdigest()


def current_windows_identity() -> str:
    return os.environ.get("USERNAME") or os.getlogin()


def cursor_environment_problem(environ: dict[str, str] | None = None) -> str | None:
    values = os.environ if environ is None else environ
    for name in CURSOR_ENV:
        if values.get(name):
            return "CURSOR_ENVIRONMENT_REJECTED"
    return None


def resolved_custody_problem(path: Path, *, source_root: Path) -> str | None:
    try:
        resolved = path.resolve()
        source = source_root.resolve()
    except OSError:
        return "CUSTODY_PATH_REJECTED"
    text = str(resolved).lower()
    if not resolved.is_absolute():
        return "CUSTODY_PATH_REJECTED"
    if resolved == source or source in resolved.parents or resolved in source.parents:
        return "CUSTODY_PATH_REJECTED"
    for marker in FORBIDDEN_MARKERS:
        if marker in text:
            return "CUSTODY_PATH_REJECTED"
    return None


def isolation_problem(current_identity: str, cursor_identity: str | None) -> str | None:
    if cursor_identity is None or cursor_identity.strip() == "":
        return "CURSOR_IDENTITY_UNAVAILABLE"
    if current_identity.strip() == "" or current_identity == cursor_identity:
        return "CURSOR_IDENTITY_NOT_ISOLATED"
    return None


def overwrite_problem(custody: Path) -> str | None:
    if (custody / KEY_NAME).exists() or (custody / PACKET_NAME).exists():
        return "KEY_OVERWRITE_REJECTED"
    return None


def acl_problem(acl_text: str, operator_identity: str) -> str | None:
    lowered = acl_text.lower()
    if "everyone" in lowered or "builtin\\users" in lowered:
        return "ACL_REJECTED"
    if "authenticated users" in lowered:
        return "ACL_REJECTED"
    if operator_identity.lower() not in lowered:
        return "ACL_REJECTED"
    if "nt authority\\system" not in lowered or "builtin\\administrators" not in lowered:
        return "ACL_REJECTED"
    allowed = {
        operator_identity.lower(),
        "nt authority\\system",
        "builtin\\administrators",
    }
    for raw in acl_text.splitlines():
        line = raw.strip()
        if ":(" not in line or line.lower().startswith("successfully"):
            continue
        left = line.split(":(", 1)[0]
        principal = _acl_principal(left)
        if principal not in allowed:
            return "ACL_REJECTED"
    return None


def _acl_principal(left: str) -> str:
    upper = left.upper()
    for marker in ("NT AUTHORITY\\", "BUILTIN\\"):
        index = upper.rfind(marker)
        if index >= 0:
            return left[index:].strip().lower()
    return left.split()[-1].strip().lower()


def apply_windows_acl(path: Path, operator_identity: str) -> str:
    subprocess.check_call(["icacls", str(path), "/inheritance:r"])
    for principal in (*OS_PRINCIPALS, operator_identity):
        subprocess.check_call(["icacls", str(path), "/grant:r", f"{principal}:F"])
    return subprocess.check_output(["icacls", str(path)], text=True)


def public_packet(modulus: int, exponent: int) -> dict[str, object]:
    fingerprint = independent_fingerprint(modulus, exponent)
    repository = trust_anchor_fingerprint(modulus, exponent)
    if fingerprint != repository:
        raise ValueError("FINGERPRINT_MISMATCH")
    pin = approach_b_pin_problem(modulus, fingerprint)
    if pin is not None:
        raise ValueError(pin)
    if modulus == ALPACA_PUBLIC_MODULUS:
        raise ValueError("ALPACA_TRUST_ANCHOR_REJECTED")
    if TRUST_ANCHOR_MODULUS is not None:
        raise ValueError("TRUST_ANCHOR_UNEXPECTED")
    return {
        "bits": modulus.bit_length(),
        "exponent": exponent,
        "fingerprint": fingerprint,
        "modulus": str(modulus),
    }


def provision(
    custody: Path,
    *,
    source_root: Path,
    passphrase_reader: Callable[[str], str],
    current_identity: str,
    cursor_identity: str | None,
    fixture_label: str | None,
    acl_reader: Callable[[Path, str], str] | None = None,
) -> dict[str, object]:
    if fixture_label is not None and fixture_label != DISPOSABLE_TEST_FIXTURE:
        raise ValueError("FIXTURE_LABEL_REJECTED")
    if fixture_label is None:
        env_problem = cursor_environment_problem()
        if env_problem is not None:
            raise ValueError(env_problem)
        isolated = isolation_problem(current_identity, cursor_identity)
        if isolated is not None:
            raise ValueError(isolated)
    path_problem = resolved_custody_problem(custody, source_root=source_root)
    if path_problem is not None:
        raise ValueError(path_problem)
    existing = overwrite_problem(custody)
    if existing is not None:
        raise ValueError(existing)
    passphrase = passphrase_reader("PostgreSQL signing passphrase: ")
    if passphrase == "":
        raise ValueError("PASSPHRASE_REJECTED")
    custody.mkdir(parents=True, exist_ok=True)
    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    key_path = custody / KEY_NAME
    key_path.write_bytes(
        key.private_bytes(
            Encoding.PEM,
            PrivateFormat.PKCS8,
            BestAvailableEncryption(passphrase.encode("utf-8")),
        )
    )
    if acl_reader is None:
        acl_text = apply_windows_acl(key_path, current_identity)
    else:
        acl_text = acl_reader(key_path, current_identity)
    problem = acl_problem(acl_text, current_identity)
    if problem is not None:
        key_path.unlink(missing_ok=True)
        raise ValueError(problem)
    public = key.public_key().public_numbers()
    packet = public_packet(int(public.n), int(public.e))
    packet_path = custody / PACKET_NAME
    packet_path.write_text(json.dumps(packet, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return packet


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Operator-local PostgreSQL signing-key provision")
    parser.add_argument("--production", action="store_true")
    parser.add_argument("--cursor-identity", default="")
    parser.add_argument("--expected-commit", required=True)
    args = parser.parse_args(argv)
    if not args.production:
        print("PRODUCTION_FLAG_REQUIRED")
        return 2
    root = Path(__file__).resolve().parents[2]
    commit = subprocess.check_output(
        ["git", "-C", str(root), "rev-parse", "HEAD"],
        text=True,
    ).strip()
    dirty = subprocess.check_output(
        ["git", "-C", str(root), "status", "--porcelain"],
        text=True,
    )
    if commit != args.expected_commit or dirty.strip() != "":
        print("SOURCE_MISMATCH")
        return 2
    try:
        packet = provision(
            PRODUCTION_CUSTODY,
            source_root=root,
            passphrase_reader=getpass.getpass,
            current_identity=current_windows_identity(),
            cursor_identity=args.cursor_identity,
            fixture_label=None,
        )
    except ValueError as exc:
        print(str(exc))
        return 2
    print(json.dumps(packet, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
