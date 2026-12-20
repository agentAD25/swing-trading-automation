"""Windows dedicated-service ACL setup tests. No service mutation."""

from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tests" / "unit" / "prepare_attended_test_service.ps1"
PROCEDURE = ROOT / "docs" / "lane4" / "attended_bootstrap_operator_procedure.md"
OPERATOR_SID = "S-1-5-21-3743536133-2908991368-2530198406-1001"
DEDICATED = "postgresql-swingtrade-16"
PROTECTED = "postgresql-x64-16"


def _powershell(command: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["powershell", "-NoProfile", "-Command", command],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def _script(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["powershell", "-NoProfile", "-File", str(SCRIPT), *args],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def _sdshow(name: str) -> str:
    completed = subprocess.run(
        ["sc.exe", "sdshow", name],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert completed.returncode == 0
    return "".join(line.strip() for line in completed.stdout.splitlines() if line.strip())


def test_script_targets_verified_operator_sid_not_caller() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    assert OPERATOR_SID in source
    assert 'OperatorAccountName = "AlphaDrip"' in source
    assert "Resolve-OperatorSid" in source
    assert "NTAccount" in source
    assert "Add-OperatorAce $dedicatedDescriptor $operatorSid" in source
    assert "sdset $DedicatedName $updatedDescriptor" in source
    assert "$sid = $identity.User.Value" not in source
    assert "RPWPLC;;;$sid" not in source
    assert "postgresql-x64-16" in source
    assert "sdset $ProtectedName" not in source


def test_procedure_names_jsonl_evidence_and_not_json() -> None:
    text = PROCEDURE.read_text(encoding="utf-8")
    assert "bootstrap-evidence.jsonl" in text
    assert "bootstrap-evidence.json" not in text.replace("bootstrap-evidence.jsonl", "")
    assert "-Apply" in text
    assert "-Validate" in text
    assert OPERATOR_SID in text


def test_powershell_51_parses_setup_script() -> None:
    completed = _powershell(
        "$PSVersionTable.PSVersion.ToString(); "
        "$errors = $null; "
        "$tokens = $null; "
        "[void][System.Management.Automation.Language.Parser]::ParseFile("
        f"'{SCRIPT}', [ref]$tokens, [ref]$errors); "
        "if ($errors) { $errors | ForEach-Object { $_.ToString() }; exit 2 }; "
        "Write-Host 'PARSE_OK'"
    )
    combined = completed.stdout + completed.stderr
    assert completed.returncode == 0, combined
    assert "PARSE_OK" in combined
    version = _powershell("$PSVersionTable.PSVersion.Major")
    assert version.stdout.strip() == "5"


def test_operator_sid_lookup_matches_expected_identity() -> None:
    completed = _powershell(
        f". '{SCRIPT}'; "
        "$sid = Resolve-OperatorSid; "
        "Write-Host $sid; "
        "$back = (New-Object System.Security.Principal.SecurityIdentifier($sid))."
        "Translate([System.Security.Principal.NTAccount]).Value; "
        "Write-Host $back"
    )
    combined = completed.stdout + completed.stderr
    assert completed.returncode == 0, combined
    assert OPERATOR_SID in combined
    assert r"DESKTOP-OL6M08L\AlphaDrip" in combined


def test_sddl_merge_preserves_existing_aces_and_is_idempotent() -> None:
    completed = _powershell(
        f". '{SCRIPT}'; "
        "$before = 'D:(A;;CCLCSWRPWPDTLOCRRC;;;SY)"
        "(A;;CCDCLCSWRPWPDTLOCRSDRCWDWO;;;BA)"
        "(A;;CCLCSWLOCRRC;;;IU)"
        "(A;;CCLCSWLOCRRC;;;SU)'; "
        f"$after = Add-OperatorAce $before '{OPERATOR_SID}'; "
        "Write-Host $after; "
        f"$again = Add-OperatorAce $after '{OPERATOR_SID}'; "
        "Write-Host ('idempotent=' + ($again -eq $after)); "
        "Write-Host ('preserved=' + (Test-PreservedAces $before $after)); "
        f"Write-Host ('ace=' + (Test-OperatorAce $after '{OPERATOR_SID}'))"
    )
    combined = completed.stdout + completed.stderr
    assert completed.returncode == 0, combined
    assert "(A;;CCLCSWRPWPDTLOCRRC;;;SY)" in combined
    assert "(A;;CCDCLCSWRPWPDTLOCRSDRCWDWO;;;BA)" in combined
    assert "(A;;CCLCSWLOCRRC;;;IU)" in combined
    assert "(A;;CCLCSWLOCRRC;;;SU)" in combined
    assert f"(A;;RPWPLC;;;{OPERATOR_SID})" in combined
    assert "idempotent=True" in combined
    assert "preserved=True" in combined
    assert "ace=True" in combined


def test_windows_canonical_operator_ace_is_accepted() -> None:
    completed = _powershell(
        f". '{SCRIPT}'; "
        "$canonical = 'D:(A;;CCLCSWRPWPDTLOCRRC;;;SY)"
        "(A;;CCDCLCSWRPWPDTLOCRSDRCWDWO;;;BA)"
        "(A;;CCLCSWLOCRRC;;;IU)"
        "(A;;CCLCSWLOCRRC;;;SU)"
        f"(A;;LCRPWP;;;{OPERATOR_SID})"
        "S:(AU;FA;CCDCLCSWRPWPDTLOCRSDRCWDWO;;;WD)'; "
        "$written = 'D:(A;;CCLCSWRPWPDTLOCRRC;;;SY)"
        "(A;;CCDCLCSWRPWPDTLOCRSDRCWDWO;;;BA)"
        "(A;;CCLCSWLOCRRC;;;IU)"
        "(A;;CCLCSWLOCRRC;;;SU)"
        f"(A;;RPWPLC;;;{OPERATOR_SID})'; "
        f"Write-Host ('canonical=' + (Test-OperatorAce $canonical '{OPERATOR_SID}')); "
        f"Write-Host ('written=' + (Test-OperatorAce $written '{OPERATOR_SID}')); "
        f"$again = Add-OperatorAce $canonical '{OPERATOR_SID}'; "
        "Write-Host ('idempotent=' + ($again -eq $canonical)); "
        "$before = 'D:(A;;CCLCSWRPWPDTLOCRRC;;;SY)"
        "(A;;CCDCLCSWRPWPDTLOCRSDRCWDWO;;;BA)"
        "(A;;CCLCSWLOCRRC;;;IU)"
        "(A;;CCLCSWLOCRRC;;;SU)'; "
        "Write-Host ('preserved=' + (Test-PreservedAces $before $canonical))"
    )
    combined = completed.stdout + completed.stderr
    assert completed.returncode == 0, combined
    assert "canonical=True" in combined
    assert "written=True" in combined
    assert "idempotent=True" in combined
    assert "preserved=True" in combined


def test_broadened_or_missing_operator_rights_are_rejected() -> None:
    completed = _powershell(
        f". '{SCRIPT}'; "
        f"$broad = 'D:(A;;LCRPWPSD;;;{OPERATOR_SID})'; "
        f"$missing = 'D:(A;;LCRP;;;{OPERATOR_SID})'; "
        f"Write-Host ('broad=' + (Test-OperatorAce $broad '{OPERATOR_SID}')); "
        f"Write-Host ('missing=' + (Test-OperatorAce $missing '{OPERATOR_SID}'))"
    )
    combined = completed.stdout + completed.stderr
    assert completed.returncode == 0, combined
    assert "broad=False" in combined
    assert "missing=False" in combined


def test_wrong_sid_is_rejected_by_merge() -> None:
    completed = _powershell(
        f". '{SCRIPT}'; "
        "$before = 'D:(A;;CCLCSWRPWPDTLOCRRC;;;SY)'; "
        "try { "
        "Add-OperatorAce $before 'S-1-5-21-1-2-3-4' | Out-Null; "
        "Write-Host 'WRONG_SID_ACCEPTED'; exit 0 "
        "} catch { Write-Host $_.Exception.Message; exit 2 }"
    )
    combined = completed.stdout + completed.stderr
    assert "WRONG_SID_ACCEPTED" not in combined
    assert completed.returncode != 0
    assert "OPERATOR_IDENTITY_UNEXPECTED" in combined


def test_read_only_inspection_does_not_change_service_descriptors() -> None:
    dedicated_before = _sdshow(DEDICATED)
    protected_before = _sdshow(PROTECTED)
    completed = _script()
    combined = completed.stdout + completed.stderr
    assert completed.returncode == 0, combined
    assert f"operator_sid={OPERATOR_SID}" in combined
    assert "READ_ONLY complete" in combined
    assert "TEST_SERVICE_SETUP_APPLIED" not in combined
    assert _sdshow(DEDICATED) == dedicated_before
    assert _sdshow(PROTECTED) == protected_before


def test_non_elevated_apply_is_rejected_without_acl_change() -> None:
    dedicated_before = _sdshow(DEDICATED)
    protected_before = _sdshow(PROTECTED)
    completed = _script("-Apply")
    combined = completed.stdout + completed.stderr
    assert completed.returncode != 0
    assert "ELEVATION_REQUIRED" in combined
    assert "TEST_SERVICE_SETUP_APPLIED" not in combined
    assert _sdshow(DEDICATED) == dedicated_before
    assert _sdshow(PROTECTED) == protected_before


def test_validate_accepts_canonical_operator_ace_without_service_mutation() -> None:
    dedicated_before = _sdshow(DEDICATED)
    protected_before = _sdshow(PROTECTED)
    completed = _script("-Validate")
    combined = completed.stdout + completed.stderr
    canonical = f"(A;;LCRPWP;;;{OPERATOR_SID})"
    written = f"(A;;RPWPLC;;;{OPERATOR_SID})"
    if canonical in dedicated_before or written in dedicated_before:
        assert completed.returncode == 0, combined
        assert "OPERATOR_SERVICE_RIGHTS_PRESENT" in combined
        assert "operator_ace_present=True" in combined
    else:
        assert completed.returncode != 0
        assert "OPERATOR_SERVICE_RIGHTS_ABSENT" in combined
    assert _sdshow(DEDICATED) == dedicated_before
    assert _sdshow(PROTECTED) == protected_before
    assert OPERATOR_SID in dedicated_before
    assert "(A;;CCLCSWRPWPDTLOCRRC;;;SY)" in dedicated_before
    assert "(A;;CCDCLCSWRPWPDTLOCRSDRCWDWO;;;BA)" in dedicated_before
    assert "(A;;CCLCSWLOCRRC;;;IU)" in dedicated_before
    assert "(A;;CCLCSWLOCRRC;;;SU)" in dedicated_before
