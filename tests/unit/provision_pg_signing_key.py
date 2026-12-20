"""Operator-local PostgreSQL signing-key provisioning. Not production authority."""

from __future__ import annotations

import argparse
import ctypes
import getpass
import hashlib
import json
import os
import subprocess
from collections.abc import Callable, Iterable
from ctypes import wintypes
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
TEMP_KEY_NAME = "pg-dev-schema.pk8.partial"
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
SAFE_CODES = frozenset(
    {
        "ACL_REJECTED",
        "ALPACA_TRUST_ANCHOR_REJECTED",
        "CURSOR_ENVIRONMENT_REJECTED",
        "CURSOR_IDENTITY_NOT_ISOLATED",
        "CURSOR_IDENTITY_SPOOF_REJECTED",
        "CURSOR_IDENTITY_UNAVAILABLE",
        "CUSTODY_PARENT_ACCESSIBLE",
        "CUSTODY_PATH_REJECTED",
        "CUSTODY_STATE_REJECTED",
        "FINGERPRINT_MISMATCH",
        "KEY_OVERWRITE_REJECTED",
        "KEY_WRITE_FAILED",
        "PASSPHRASE_REJECTED",
        "PRODUCTION_FLAG_REQUIRED",
        "SCRIPT_HASH_MISMATCH",
        "SOURCE_MISMATCH",
        "TRUST_ANCHOR_ABSENT",
        "TRUST_ANCHOR_UNEXPECTED",
    }
)


def independent_fingerprint(modulus: int, exponent: int) -> str:
    size = (modulus.bit_length() + 7) // 8
    material = modulus.to_bytes(size, "big") + exponent.to_bytes(4, "big")
    return hashlib.sha256(material).hexdigest()


def current_windows_identity() -> str:
    try:
        return subprocess.check_output(["whoami"], text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return os.environ.get("USERNAME") or ""


def current_windows_sid() -> str | None:
    try:
        raw = subprocess.check_output(
            ["whoami", "/user", "/fo", "csv", "/nh"],
            text=True,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    parts = [item.strip().strip('"') for item in raw.split(",")]
    if len(parts) < 2 or not parts[1].startswith("S-1-"):
        return None
    return parts[1]


def account_sid(account: str) -> str | None:
    if account.strip() == "":
        return None
    if account.upper().startswith("S-1-"):
        return account
    name = ctypes.c_wchar_p(account)
    sid = ctypes.create_string_buffer(256)
    sid_size = wintypes.DWORD(256)
    domain = ctypes.create_unicode_buffer(256)
    domain_size = wintypes.DWORD(256)
    use = wintypes.DWORD(0)
    ok = ctypes.windll.advapi32.LookupAccountNameW(
        None,
        name,
        sid,
        ctypes.byref(sid_size),
        domain,
        ctypes.byref(domain_size),
        ctypes.byref(use),
    )
    if not ok:
        return None
    text = ctypes.c_wchar_p()
    converted = ctypes.windll.advapi32.ConvertSidToStringSidW(sid, ctypes.byref(text))
    if not converted or text.value is None:
        return None
    value = text.value
    ctypes.windll.kernel32.LocalFree(text)
    return value


def observed_cursor_sids() -> frozenset[str] | None:
    command = (
        "Get-CimInstance Win32_Process -Filter \"Name='Cursor.exe'\" | "
        "ForEach-Object { $o = Invoke-CimMethod -InputObject $_ -MethodName GetOwner; "
        "if ($o.User) { \"$($o.Domain)\\$($o.User)\" } }"
    )
    try:
        raw = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", command],
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        raw = ""
    names = {line.strip() for line in raw.splitlines() if line.strip()}
    if not names:
        profile = Path.home() / "AppData" / "Roaming" / "Cursor"
        if profile.exists():
            sid = current_windows_sid()
            return None if sid is None else frozenset({sid})
        return None
    sids: set[str] = set()
    for name in names:
        sid = account_sid(name)
        if sid is None:
            return None
        sids.add(sid)
    return frozenset(sids)


def cursor_environment_problem(environ: dict[str, str] | None = None) -> str | None:
    values = os.environ if environ is None else environ
    for name in CURSOR_ENV:
        if values.get(name):
            return "CURSOR_ENVIRONMENT_REJECTED"
    return None


def isolation_problem(current_sid: str | None, cursor_sids: frozenset[str] | None) -> str | None:
    if current_sid is None or current_sid.strip() == "":
        return "CURSOR_IDENTITY_UNAVAILABLE"
    if cursor_sids is None or len(cursor_sids) == 0:
        return "CURSOR_IDENTITY_UNAVAILABLE"
    if current_sid in cursor_sids:
        return "CURSOR_IDENTITY_NOT_ISOLATED"
    return None


def reparse_problem(path: Path) -> str | None:
    current = path
    seen: set[Path] = set()
    while current not in seen:
        seen.add(current)
        try:
            if current.exists() and current.is_symlink():
                return "CUSTODY_PATH_REJECTED"
            if current.exists() and bool(os.lstat(current).st_file_attributes & 0x400):
                return "CUSTODY_PATH_REJECTED"
        except (AttributeError, OSError):
            try:
                if current.exists() and current.is_symlink():
                    return "CUSTODY_PATH_REJECTED"
            except OSError:
                return "CUSTODY_PATH_REJECTED"
        parent = current.parent
        if parent == current:
            break
        current = parent
    return None


def resolved_custody_problem(path: Path, *, source_root: Path) -> str | None:
    reparse = reparse_problem(path)
    if reparse is not None:
        return reparse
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


def unexpected_custody_problem(custody: Path) -> str | None:
    if not custody.exists():
        return None
    if not custody.is_dir():
        return "CUSTODY_STATE_REJECTED"
    try:
        entries = list(custody.iterdir())
    except OSError:
        return "CUSTODY_STATE_REJECTED"
    if entries:
        return "CUSTODY_STATE_REJECTED"
    return None


def overwrite_problem(custody: Path) -> str | None:
    if (custody / KEY_NAME).exists() or (custody / PACKET_NAME).exists():
        return "KEY_OVERWRITE_REJECTED"
    if (custody / TEMP_KEY_NAME).exists():
        return "CUSTODY_STATE_REJECTED"
    return unexpected_custody_problem(custody)


def acl_problem(acl_text: str, operator_identity: str) -> str | None:
    lowered = acl_text.lower()
    if "everyone" in lowered or "builtin\\users" in lowered:
        return "ACL_REJECTED"
    if "authenticated users" in lowered:
        return "ACL_REJECTED"
    if "(i)" in lowered:
        return "ACL_REJECTED"
    if operator_identity.lower() not in lowered:
        return "ACL_REJECTED"
    if "nt authority\\system" not in lowered or "builtin\\administrators" not in lowered:
        return "ACL_REJECTED"
    allowed = {
        operator_identity.lower(),
        operator_identity.split("\\")[-1].lower(),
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
    token = left.split()[-1].strip()
    return token.lower()


def read_acl(path: Path) -> str:
    return subprocess.check_output(["icacls", str(path)], text=True)


def apply_windows_acl(path: Path, operator_identity: str) -> str:
    subprocess.check_call(["icacls", str(path), "/inheritance:r"])
    for principal in (*OS_PRINCIPALS, operator_identity):
        subprocess.check_call(["icacls", str(path), "/grant:r", f"{principal}:F"])
    return read_acl(path)


def parent_access_problem(path: Path, agent_sids: Iterable[str]) -> str | None:
    current = path if path.exists() else path.parent
    agent = {sid for sid in agent_sids if sid}
    if not agent:
        return "CURSOR_IDENTITY_UNAVAILABLE"
    while True:
        if current.exists():
            try:
                acl_text = read_acl(current)
            except (OSError, subprocess.CalledProcessError):
                return "CUSTODY_PARENT_ACCESSIBLE"
            for sid in agent:
                account = _sid_account(sid)
                if sid.lower() in acl_text.lower():
                    return "CUSTODY_PARENT_ACCESSIBLE"
                if account and account.lower() in acl_text.lower():
                    return "CUSTODY_PARENT_ACCESSIBLE"
                short = account.split("\\")[-1].lower() if account else ""
                if short and short in acl_text.lower():
                    return "CUSTODY_PARENT_ACCESSIBLE"
        parent = current.parent
        if parent == current:
            break
        current = parent
    return None


def _sid_account(sid: str) -> str:
    try:
        raw = subprocess.check_output(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                f"$s = New-Object System.Security.Principal.SecurityIdentifier('{sid}'); "
                "$s.Translate([System.Security.Principal.NTAccount]).Value",
            ],
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return ""
    return raw.strip()


def agent_file_access_problem(acl_text: str, agent_sids: Iterable[str]) -> str | None:
    lowered = acl_text.lower()
    for sid in agent_sids:
        account = _sid_account(sid)
        if sid.lower() in lowered:
            return "ACL_REJECTED"
        if account and account.lower() in lowered:
            return "ACL_REJECTED"
        short = account.split("\\")[-1].lower() if account else ""
        if short and short in lowered and short not in {"system", "administrators"}:
            return "ACL_REJECTED"
    return None


def public_packet(modulus: int, exponent: int) -> dict[str, object]:
    if exponent != 65537 or modulus.bit_length() < 3072:
        raise ValueError("TRUST_ANCHOR_ABSENT")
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


def _cleanup(paths: Iterable[Path]) -> None:
    for path in paths:
        try:
            if path.is_file():
                path.unlink()
        except OSError:
            continue


def provision(
    custody: Path,
    *,
    source_root: Path,
    passphrase_reader: Callable[[str], str],
    current_identity: str,
    fixture_label: str | None,
    acl_reader: Callable[[Path, str], str] | None = None,
    current_sid: str | None = None,
    cursor_sids: frozenset[str] | None = None,
    key_writer: Callable[[Path, bytes], None] | None = None,
) -> dict[str, object]:
    if fixture_label is not None and fixture_label != DISPOSABLE_TEST_FIXTURE:
        raise ValueError("FIXTURE_LABEL_REJECTED")
    if fixture_label is None:
        env_problem = cursor_environment_problem()
        if env_problem is not None:
            raise ValueError(env_problem)
        isolated = isolation_problem(
            current_sid if current_sid is not None else current_windows_sid(),
            cursor_sids if cursor_sids is not None else observed_cursor_sids(),
        )
        if isolated is not None:
            raise ValueError(isolated)
    path_problem = resolved_custody_problem(custody, source_root=source_root)
    if path_problem is not None:
        raise ValueError(path_problem)
    existing = overwrite_problem(custody)
    if existing is not None:
        raise ValueError(existing)
    agent_sids = cursor_sids if cursor_sids is not None else observed_cursor_sids()
    if fixture_label is None:
        parent_problem = parent_access_problem(
            custody.parent,
            agent_sids or frozenset(),
        )
        if parent_problem is not None:
            raise ValueError(parent_problem)
    passphrase = passphrase_reader("PostgreSQL signing passphrase: ")
    if passphrase == "":
        raise ValueError("PASSPHRASE_REJECTED")
    created = not custody.exists()
    custody.mkdir(parents=True, exist_ok=True)
    key_path = custody / KEY_NAME
    temp_path = custody / TEMP_KEY_NAME
    packet_path = custody / PACKET_NAME
    try:
        if acl_reader is None:
            dir_acl = apply_windows_acl(custody, current_identity)
        else:
            dir_acl = acl_reader(custody, current_identity)
        dir_problem = acl_problem(dir_acl, current_identity)
        if dir_problem is not None:
            raise ValueError(dir_problem)
        if fixture_label is None:
            agent_problem = agent_file_access_problem(dir_acl, agent_sids or frozenset())
            if agent_problem is not None:
                raise ValueError(agent_problem)
        key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
        if key.key_size < 3072:
            raise ValueError("TRUST_ANCHOR_ABSENT")
        payload = key.private_bytes(
            Encoding.PEM,
            PrivateFormat.PKCS8,
            BestAvailableEncryption(passphrase.encode("utf-8")),
        )
        if b"BEGIN ENCRYPTED PRIVATE KEY" not in payload:
            raise ValueError("KEY_WRITE_FAILED")
        writer = key_writer or (lambda path, data: path.write_bytes(data))
        writer(temp_path, payload)
        if acl_reader is None:
            acl_text = apply_windows_acl(temp_path, current_identity)
        else:
            acl_text = acl_reader(temp_path, current_identity)
        problem = acl_problem(acl_text, current_identity)
        if problem is not None:
            raise ValueError(problem)
        if fixture_label is None:
            agent_problem = agent_file_access_problem(acl_text, agent_sids or frozenset())
            if agent_problem is not None:
                raise ValueError(agent_problem)
        temp_path.replace(key_path)
        public = key.public_key().public_numbers()
        packet = public_packet(int(public.n), int(public.e))
        packet_path.write_text(
            json.dumps(packet, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        if acl_reader is None:
            packet_acl = apply_windows_acl(packet_path, current_identity)
            packet_problem = acl_problem(packet_acl, current_identity)
            if packet_problem is not None:
                raise ValueError(packet_problem)
        return packet
    except Exception:
        _cleanup((temp_path, key_path, packet_path))
        if created and custody.exists():
            try:
                if not any(custody.iterdir()):
                    custody.rmdir()
            except OSError:
                pass
        raise


def _safe_code(exc: BaseException) -> str:
    text = str(exc)
    if text in SAFE_CODES:
        return text
    return "KEY_WRITE_FAILED"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Operator-local PostgreSQL signing-key provision")
    parser.add_argument("--production", action="store_true")
    parser.add_argument("--cursor-identity", default=None)
    parser.add_argument("--expected-commit", required=True)
    parser.add_argument("--expected-script-sha256", required=True)
    args = parser.parse_args(argv)
    if args.cursor_identity is not None:
        print("CURSOR_IDENTITY_SPOOF_REJECTED")
        return 2
    if not args.production:
        print("PRODUCTION_FLAG_REQUIRED")
        return 2
    root = Path(__file__).resolve().parents[2]
    script = Path(__file__).resolve()
    digest = hashlib.sha256(script.read_bytes()).hexdigest()
    if digest != args.expected_script_sha256:
        print("SCRIPT_HASH_MISMATCH")
        return 2
    try:
        commit = subprocess.check_output(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            text=True,
        ).strip()
        dirty = subprocess.check_output(
            ["git", "-C", str(root), "status", "--porcelain"],
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        print("SOURCE_MISMATCH")
        return 2
    if commit != args.expected_commit or dirty.strip() != "":
        print("SOURCE_MISMATCH")
        return 2
    try:
        packet = provision(
            PRODUCTION_CUSTODY,
            source_root=root,
            passphrase_reader=getpass.getpass,
            current_identity=current_windows_identity(),
            fixture_label=None,
        )
    except Exception as exc:
        print(_safe_code(exc))
        return 2
    print(json.dumps(packet, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
