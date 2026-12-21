"""Session publication and fail-fast reads. No broker socket is opened."""

from __future__ import annotations

import ast
import inspect
import json
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from swingtrade.alpaca_paper_account_runtime import (
    AccountRuntimeError,
    RuntimeClassification,
    RuntimeDecision,
)
from swingtrade.alpaca_paper_broker_read import BrokerReadDecision, ReadClassification
from swingtrade.alpaca_paper_campaign import (
    ATTENDED_CONFIRMATION,
    begin_attended_session,
    canonical_campaign,
    inspect_installed_publication,
    publication_high,
    publication_seal,
)
from swingtrade.alpaca_paper_campaign_sign import SignError
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_m13_acceptance import _contained, artifact_authorization, execute
from swingtrade.alpaca_paper_observations import ClockObservation
from tests.unit.test_alpaca_paper_support import ACCOUNT, EXPONENT, MODULUS, SID, sign

VERIFIED = {"commit": "a" * 40, "status": "VERIFIED", "tree": "b" * 40}


def test_begin_session_has_no_clock_or_path_argument() -> None:
    assert inspect.signature(begin_attended_session).parameters == {}
    assert inspect.signature(artifact_authorization).parameters == {}
    source = Path(begin_attended_session.__code__.co_filename).read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "begin_attended_session":
            assert [item.arg for item in node.args.args] == []
    assert "urlopen" not in source
    assert "read_paper_account" not in source


def test_noninteractive_and_wrong_phrase_do_not_write(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _redirect(monkeypatch, tmp_path)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    monkeypatch.setattr("sys.stdout.isatty", lambda: False)
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_campaign._attended_deployment_authorized",
        lambda: False,
    )
    with pytest.raises(GrantError) as closed:
        begin_attended_session()
    assert closed.value.reason == "SESSION_NOT_ATTENDED"
    assert not _session_path(tmp_path).exists()
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_campaign._attended_deployment_authorized",
        lambda: False,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.artifact_authorization",
        lambda: "AUTHORIZED",
    )
    monkeypatch.setattr("builtins.input", lambda _prompt: "no")
    with pytest.raises(GrantError) as declined:
        begin_attended_session()
    assert declined.value.reason == "SESSION_NOT_ATTENDED"
    assert not _session_path(tmp_path).exists()


def test_recorded_packet_decision_publishes_without_typed_phrase(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _install(monkeypatch, tmp_path, session=None)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_campaign._attended_deployment_authorized",
        lambda: True,
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.artifact_authorization",
        lambda: "AUTHORIZED",
    )
    monkeypatch.setattr(
        "builtins.input",
        lambda _prompt: (_ for _ in ()).throw(AssertionError("typed confirmation")),
    )
    assert begin_attended_session() == "SESSION_PUBLISHED"
    assert _session_path(tmp_path).is_file()


def test_missing_session_publishes_the_current_clock_without_touching_bundles(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = _install(monkeypatch, tmp_path, session=None)
    bundles = _bundle_bytes(root)
    ledger = root / "acctget0001" / "ledger.json"
    ledger.parent.mkdir()
    ledger.write_bytes(b'{"count": 1}')
    _attend(monkeypatch)
    assert begin_attended_session() == "SESSION_PUBLISHED"
    assert _bundle_bytes(root) == bundles
    assert ledger.read_bytes() == b'{"count": 1}'
    text = _session_path(tmp_path).read_text(encoding="ascii")
    parsed = datetime.strptime(text.strip(), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    assert datetime.now(UTC) - parsed < timedelta(seconds=5)
    assert begin_attended_session() == "SESSION_ALREADY_CURRENT"
    assert _session_path(tmp_path).read_text(encoding="ascii") == text
    publication, session = inspect_installed_publication()
    assert publication == "PUBLICATION_VERIFIED"
    assert session == "CURRENT"
    rendered = json.dumps({"publication": publication, "session": session})
    assert ACCOUNT not in rendered


@pytest.mark.parametrize(
    ("mutate", "reason"),
    [
        ("revoke", "GRANT_REVOKED"),
        ("signature", "GRANT_SIGNATURE_INVALID"),
        ("sid", "IDENTITY_MISMATCH"),
        ("acl", "ACL_REJECTED"),
        ("incoming", "PARTIAL_PUBLICATION"),
        ("symlink", "PATH_SUBSTITUTE"),
    ],
)
def test_publication_failures_do_not_start_a_session(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mutate: str, reason: str
) -> None:
    root = _install(monkeypatch, tmp_path, session=None)
    before = _bundle_bytes(root)
    if mutate == "revoke":
        _install(monkeypatch, tmp_path, session=None, revoked=["campaign0001"])
        before = _bundle_bytes(root)
    elif mutate == "signature":
        blob = bytearray((root / "campaign.bundle").read_bytes())
        index = len(b"SWTG1\n")
        blob[index] = ord("b") if blob[index] != ord("b") else ord("c")
        campaign = bytes(blob)
        revocation = (root / "campaign-revocation.bundle").read_bytes()
        (root / "campaign.bundle").write_bytes(campaign)
        (root / "authorization.seal").write_bytes(publication_seal(1, campaign, revocation))
        before = _bundle_bytes(root)
    elif mutate == "sid":
        monkeypatch.setattr(
            "swingtrade.alpaca_paper_grant.current_windows_sid",
            lambda: "S-1-5-21-9-9-9-9",
        )
    elif mutate == "acl":
        def denied(_path: Path) -> str:
            raise SignError("ACL_REJECTED")

        monkeypatch.setattr(
            "swingtrade.alpaca_paper_campaign_sign.protect_authorization_tree",
            denied,
        )
    elif mutate == "incoming":
        (root / "attended-session.txt.incoming").write_bytes(b"partial\n")
    else:
        original = Path.is_symlink

        def substituted(self: Path) -> bool:
            return self.name == "attended-session.txt" or original(self)

        monkeypatch.setattr(Path, "is_symlink", substituted)
    _attend(monkeypatch)
    with pytest.raises(GrantError) as refused:
        begin_attended_session()
    assert refused.value.reason == reason
    assert not _session_path(tmp_path).exists()
    assert _bundle_bytes(root) == before


def test_expired_future_and_malformed_sessions_are_not_current(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _install(monkeypatch, tmp_path, session=b"not-a-time\n")
    _attend(monkeypatch)
    assert begin_attended_session() == "SESSION_PUBLISHED"
    assert _session_path(tmp_path).read_bytes() != b"not-a-time\n"
    future = (datetime.now(UTC) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    _session_path(tmp_path).write_bytes(future.encode("ascii") + b"\n")
    assert begin_attended_session() == "SESSION_PUBLISHED"
    stale = (datetime.now(UTC) - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    _session_path(tmp_path).write_bytes(stale.encode("ascii") + b"\n")
    assert begin_attended_session() == "SESSION_PUBLISHED"
    with pytest.raises(GrantError) as expired:
        from swingtrade.alpaca_paper_campaign import require_attended_session

        start = datetime.now(UTC) - timedelta(hours=3)
        require_attended_session(start, datetime.now(UTC))
    assert expired.value.reason == "SESSION_EXPIRED"


def test_unintegrated_checkout_blocks_every_get(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.checkout_identity", lambda: VERIFIED
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.artifact_authorization",
        lambda: "ARTIFACT_NOT_INTEGRATED",
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.read_paper_account",
        lambda: calls.append("account"),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.read_paper_broker",
        lambda *_args, **_kwargs: calls.append("broker"),
    )
    for command in ("account", "clock", "asset", "orders", "positions", "reads"):
        result = execute(command)
        assert result["status"] == "BLOCKED"
        assert result["reason"] == "ARTIFACT_NOT_INTEGRATED"
        assert result["broker_io"] == "NOT_USED"
        assert result["live_read"] == "NOT_RUN"
    assert calls == []


def test_local_tracking_ref_and_git_output_do_not_authorize(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _git_repo(tmp_path)
    from swingtrade import alpaca_paper_m13_acceptance as runner

    monkeypatch.setattr(runner, "repo_root", lambda: tmp_path / "main")
    monkeypatch.setattr(runner, "checkout_identity", lambda: VERIFIED)
    monkeypatch.setattr(runner, "_git", lambda *_args, **_kwargs: "a" * 40)
    monkeypatch.setattr(runner, "_canonical_json", lambda _path: None)
    assert runner.artifact_authorization() == "ARTIFACT_AUTHORITY_UNAVAILABLE"
    source = Path(runner.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "artifact_authorization":
            segment = ast.get_source_segment(source, node) or ""
            assert "os.environ" not in segment
            assert "argv" not in segment
            assert "refs/remotes/origin/main" not in segment
            assert "api.github.com" in source


def test_github_containment_requires_the_same_tree_and_no_unique_commits() -> None:
    commit = "a" * 40
    tree = "b" * 40
    document = {"sha": commit, "commit": {"tree": {"sha": tree}}}
    assert _contained(commit, tree, document, {"status": "identical", "ahead_by": 0}) == (
        "AUTHORIZED"
    )
    assert _contained(commit, tree, document, {"status": "behind", "ahead_by": 0}) == "AUTHORIZED"
    ahead = {"status": "ahead", "ahead_by": 2}
    diverged = {"status": "diverged", "ahead_by": 1}
    assert _contained(commit, tree, document, ahead) == "ARTIFACT_NOT_INTEGRATED"
    assert _contained(commit, tree, document, diverged) == "ARTIFACT_NOT_INTEGRATED"
    partial = {"status": "behind", "ahead_by": 1}
    assert _contained(commit, tree, document, partial) == "ARTIFACT_NOT_INTEGRATED"
    mismatched = {"sha": commit, "commit": {"tree": {"sha": "c" * 40}}}
    identical = {"status": "identical", "ahead_by": 0}
    assert _contained(commit, tree, mismatched, identical) == "ARTIFACT_AUTHORITY_UNAVAILABLE"


def test_unapproved_checkout_fails_before_any_publication_access(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from swingtrade import alpaca_paper_campaign as campaign
    from swingtrade import alpaca_paper_m13_acceptance as runner

    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt: ATTENDED_CONFIRMATION)
    monkeypatch.setattr(runner, "checkout_identity", lambda: VERIFIED)
    monkeypatch.setattr(runner, "_canonical_json", lambda _path: None)

    def forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("publication access")

    monkeypatch.setattr(campaign, "program_data_directory", forbidden)
    monkeypatch.setattr(campaign, "_read_commitment", forbidden)
    with pytest.raises(GrantError) as refused:
        begin_attended_session()
    assert refused.value.reason == "ARTIFACT_AUTHORITY_UNAVAILABLE"
    result = execute("begin-session")
    assert result["status"] == "BLOCKED"
    assert result["reason"] == "ARTIFACT_AUTHORITY_UNAVAILABLE"
    assert result["broker_io"] == "NOT_USED"
    assert result["live_read"] == "NOT_RUN"


@pytest.mark.parametrize(
    "reason",
    [
        "HTTP_401",
        "HTTP_403",
        "HTTP_429",
        "HTTP_5XX",
        "CREDENTIAL_UNAVAILABLE",
        "ACCOUNT_BINDING_MISMATCH",
        "GRANT_REVOKED",
        "SESSION_EXPIRED",
        "LEDGER_MALFORMED",
        "TIMEOUT",
        "MALFORMED_BODY",
    ],
)
def test_first_get_failure_stops_the_sequence(
    monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    calls: list[str] = []
    _authorize_reads(monkeypatch)

    def account() -> RuntimeDecision:
        calls.append("account")
        raise AccountRuntimeError(reason)

    def broker(*_args: object, **_kwargs: object) -> BrokerReadDecision:
        calls.append("broker")
        raise AssertionError("later get")

    monkeypatch.setattr("swingtrade.alpaca_paper_m13_acceptance.read_paper_account", account)
    monkeypatch.setattr("swingtrade.alpaca_paper_m13_acceptance.read_paper_broker", broker)
    result = execute("reads")
    assert calls == ["account"]
    assert result["status"] == "FAIL"
    assert result["live_read"] == "FAIL"
    assert set(result["steps"]) == {"account"}  # type: ignore[arg-type]


def test_trading_blocked_account_stops_before_the_clock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    _authorize_reads(monkeypatch)

    def account() -> RuntimeDecision:
        calls.append("account")
        return RuntimeDecision(
            RuntimeClassification.ACCEPTED, "ACCOUNT_NOT_READY", "NOT_REQUIRED"
        )

    monkeypatch.setattr("swingtrade.alpaca_paper_m13_acceptance.read_paper_account", account)
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.read_paper_broker",
        lambda *_args, **_kwargs: calls.append("broker"),
    )
    result = execute("reads")
    assert calls == ["account"]
    assert result["status"] == "FAIL"
    assert result["reason"] == "account"
    assert result["trading_ready"] is False


def test_closed_market_is_recorded_and_is_not_trading_ready(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    _authorize_reads(monkeypatch)
    observed = datetime(2026, 12, 12, 18, 0, tzinfo=UTC)
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.read_paper_account",
        lambda: RuntimeDecision(
            RuntimeClassification.ACCEPTED, "ACCOUNT_OBSERVED", "NOT_REQUIRED"
        ),
    )

    def broker(route: str, **_kwargs: object) -> BrokerReadDecision:
        calls.append(route)
        reason = {
            "clock": "CLOCK_CLOSED",
            "asset": "ASSET_OBSERVED",
            "orders": "ORDERS_OBSERVED",
            "positions": "POSITIONS_FLAT",
        }[route]
        observation = None
        if route == "clock":
            observation = ClockObservation(
                provider_at=observed,
                is_open=False,
                observed_at=observed,
                session_id="session",
                campaign_id="campaign",
                account_id="SECRET-MARKER-ACCOUNT",
            )
        return BrokerReadDecision(
            ReadClassification.ACCEPTED, reason, "NOT_REQUIRED", observation
        )

    monkeypatch.setattr("swingtrade.alpaca_paper_m13_acceptance.read_paper_broker", broker)
    result = execute("reads")
    assert calls == ["clock", "asset", "orders", "positions"]
    assert result["status"] == "PASS"
    assert result["market_clock"] == "CLOSED"
    assert result["trading_ready"] is False
    assert "SECRET-MARKER-ACCOUNT" not in json.dumps(result)
    assert result["submit_permitted"] is False


def test_budget_exhaustion_and_order_stop_make_no_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.checkout_identity", lambda: VERIFIED
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.artifact_authorization",
        lambda: "AUTHORIZED",
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.activation",
        lambda: ("VERIFIED", object()),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance._spent_pair", lambda _grant: (30, 0)
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.read_paper_account",
        lambda: calls.append("account"),
    )
    result = execute("reads")
    assert result["status"] == "BLOCKED"
    assert result["reason"] == "READ_BUDGET_EXHAUSTED"
    assert result["broker_io"] == "NOT_USED"
    assert calls == []
    from swingtrade.alpaca_paper_campaign import classify_route

    with pytest.raises(GrantError) as posted:
        classify_route("POST", "https://paper-api.alpaca.markets/v2/orders")
    assert posted.value.reason == "ORDER_DURABILITY_UNAVAILABLE"
    with pytest.raises(GrantError) as patched:
        classify_route("PATCH", "https://paper-api.alpaca.markets/v2/orders/brk0001")
    assert patched.value.reason == "ORDER_DURABILITY_UNAVAILABLE"
    with pytest.raises(GrantError) as deleted:
        classify_route("DELETE", "https://paper-api.alpaca.markets/v2/orders/brk0001")
    assert deleted.value.reason == "ORDER_DURABILITY_UNAVAILABLE"


def _authorize_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.checkout_identity", lambda: VERIFIED
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.artifact_authorization",
        lambda: "AUTHORIZED",
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.activation",
        lambda: ("VERIFIED", object()),
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance._budget_gate", lambda *_args, **_kwargs: None
    )


def _redirect(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_campaign.program_data_directory", lambda: tmp_path
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_campaign.PRODUCTION_PUBLIC_MODULUS", MODULUS
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_campaign.PRODUCTION_PUBLIC_EXPONENT", EXPONENT
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_grant.current_windows_sid", lambda: SID
    )
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_campaign_sign.protect_authorization_tree",
        lambda _path: "ACL_RESTRICTED",
    )


def _attend(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_campaign._attended_deployment_authorized",
        lambda: False,
    )
    monkeypatch.setattr("builtins.input", lambda _prompt: ATTENDED_CONFIRMATION)
    monkeypatch.setattr(
        "swingtrade.alpaca_paper_m13_acceptance.artifact_authorization",
        lambda: "AUTHORIZED",
    )


def _install(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    session: bytes | None,
    revoked: list[str] | None = None,
) -> Path:
    _redirect(monkeypatch, tmp_path)
    root = tmp_path / "swing-trading" / "alpaca-paper-account-read"
    root.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC).replace(microsecond=0)
    fields = {
        "account_get_ceiling": 30,
        "account_id": ACCOUNT,
        "activated_at": (now - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "attendance": "attended",
        "broker_get_ceiling": 100,
        "campaign_id": "OPERATOR_LANE2_ALPACA_PAPER_VALIDATION_CAMPAIGN_AUTHORIZED",
        "durable_fields": ["intent_id", "idempotency_key", "client_order_id"],
        "expires_at": (now + timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "grant_id": "campaign0001",
        "host": "paper-api.alpaca.markets",
        "max_new_campaign": 8,
        "max_new_per_day": 3,
        "max_notional": "500",
        "max_qty": "1",
        "max_replace_per_day": 4,
        "max_withdraw_per_day": 8,
        "read_paths": [
            "/v2/account",
            "/v2/assets/AAPL",
            "/v2/calendar",
            "/v2/clock",
            "/v2/orders",
            "/v2/positions",
        ],
        "revocation_generation": 1,
        "session_hours": 2,
        "windows_sid": SID,
    }
    payload = canonical_campaign(fields)
    revocation_payload = json.dumps(
        {"generation": 1, "revoked_grant_ids": [] if revoked is None else revoked},
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    campaign = b"SWTG1\n" + sign(payload).hex().encode("ascii") + b"\n" + payload
    signed = sign(revocation_payload).hex().encode("ascii")
    revocation = b"SWTG1\n" + signed + b"\n" + revocation_payload
    (root / "campaign.bundle").write_bytes(campaign)
    (root / "campaign-revocation.bundle").write_bytes(revocation)
    (root / "authorization.seal").write_bytes(publication_seal(1, campaign, revocation))
    (root / "revocation.high").write_bytes(publication_high(1))
    if session is not None:
        (root / "attended-session.txt").write_bytes(session)
    return root


def _bundle_bytes(root: Path) -> dict[str, bytes]:
    names = (
        "campaign.bundle",
        "campaign-revocation.bundle",
        "authorization.seal",
        "revocation.high",
    )
    return {name: (root / name).read_bytes() for name in names}


def _session_path(tmp_path: Path) -> Path:
    return tmp_path / "swing-trading" / "alpaca-paper-account-read" / "attended-session.txt"


def _git_repo(root: Path) -> None:
    env = os.environ.copy()
    env.update(
        {
            "GIT_AUTHOR_NAME": "M13 Test",
            "GIT_AUTHOR_EMAIL": "m13@example.com",
            "GIT_COMMITTER_NAME": "M13 Test",
            "GIT_COMMITTER_EMAIL": "m13@example.com",
        }
    )
    repo = root / "repo"
    repo.mkdir()
    main_work = root / "main"
    side_work = root / "side"

    def git(*args: str, cwd: Path = repo) -> None:
        subprocess.run(
            ["git", "-c", "core.autocrlf=false", *args],
            cwd=cwd,
            check=True,
            capture_output=True,
            env=env,
        )

    git("init")
    (repo / "README").write_text("main\n", encoding="utf-8")
    git("add", "README")
    git("commit", "-m", "main")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    git("worktree", "add", "--detach", str(main_work), "HEAD")
    git("checkout", "-b", "side")
    (repo / "README").write_text("side\n", encoding="utf-8")
    git("add", "README")
    git("commit", "-m", "side")
    git("worktree", "add", "--detach", str(side_work), "HEAD")
