"""Attended PAPER read runner and Monday stage commands.

Operational commands call the existing campaign, ledger, account, and broker
functions. They accept no grant, transport, account id, or environment
override. A blocked activation performs no broker request. Gate C2 flags stay
false on every result.
"""

from __future__ import annotations

import http.client
import json
import os
import ssl
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from swingtrade.alpaca_paper_account_runtime import AccountRuntimeError, read_paper_account
from swingtrade.alpaca_paper_broker_read import (
    BrokerReadDecision,
    BrokerReadError,
    _BrokerGrant,
    ensure_broker_read_ledger,
    read_paper_broker,
)
from swingtrade.alpaca_paper_campaign import (
    ACCOUNT_GET_CEILING,
    BROKER_GET_CEILING,
    VerifiedCampaign,
    authorize_campaign,
    begin_attended_session,
    confirm_campaign,
    inspect_installed_publication,
    read_budget_allowed,
)
from swingtrade.alpaca_paper_grant import GrantError, program_data_directory
from swingtrade.alpaca_paper_observations import (
    AssetObservation,
    ClockObservation,
    OrdersObservation,
    PositionsObservation,
)
from swingtrade.alpaca_paper_request_budget import (
    BROKER_LEDGER_ID,
    BoundLedger,
    BudgetError,
    BudgetGrant,
)

LANE4_REMAINING = (
    "add_an_intent_mode_other_than_dry_run",
    "add_a_writer_other_than_record_dry_run_intent",
    "preserve_dry_run_as_a_separate_mode",
    "store_signed_campaign_id",
    "store_verified_alpaca_account_id",
    "store_persistent_order_and_risk_counters",
    "confirm_pre_dispatch_persistence_on_a_second_connection",
    "store_durable_broker_outcome_and_recovery",
    "use_the_single_accepted_connection_boundary",
)
COMMANDS = frozenset(
    {
        "account",
        "app-database",
        "asset",
        "budget",
        "clock",
        "begin-session",
        "init-broker-ledger",
        "inspect",
        "order",
        "orders",
        "positions",
        "postgres-rehearsal",
        "preflight",
        "reads",
        "rehearsal",
        "session",
    }
)
_GATES = {
    "cancel_permitted": False,
    "connect_allowed": False,
    "network_permitted": False,
    "replace_permitted": False,
    "resubmit_permitted": False,
    "safe_to_retry": False,
    "submit_permitted": False,
}
_IDENTITY_REASONS = frozenset(
    {"IDENTITY_MISMATCH", "IDENTITY_UNAVAILABLE", "RUNTIME_PLATFORM_DENIED"}
)
_EXIT = {"PASS": 0, "FAIL": 1, "BLOCKED": 2, "NOT_RUN": 2, "READY_TO_RUN": 3}
_CANONICAL_HOST = "api.github.com"
_COMMIT_PREFIX = "/repos/agentAD25/swing-trading-automation/commits/"
_COMPARE_PREFIX = "/repos/agentAD25/swing-trading-automation/compare/main..."
_CANONICAL_NAMES = frozenset({"api.github.com", "*.github.com"})


def repo_root() -> Path:
    """Checkout that contains this module."""

    return Path(__file__).resolve().parents[2]


def checkout_identity() -> dict[str, str]:
    """Read HEAD, tree, and a clean worktree. This does not authorize a grant."""

    root = repo_root()
    head = _git(root, ["rev-parse", "HEAD"])
    tree = _git(root, ["rev-parse", "HEAD^{tree}"])
    dirty = _git(root, ["status", "--porcelain"])
    if head is None or tree is None or dirty is None or dirty != "":
        return {"commit": "", "status": "CHECKOUT_UNVERIFIED", "tree": ""}
    if len(head) != 40 or len(tree) != 40:
        return {"commit": "", "status": "CHECKOUT_UNVERIFIED", "tree": ""}
    return {"commit": head, "status": "VERIFIED", "tree": tree}


def artifact_authorization() -> str:
    """Authorize provider I/O only when GitHub main contains this exact tree.

    A local tracking ref, a branch name, an environment value, a caller SHA,
    and a Git command result are not authorization. Offline tests may replace
    this function. They do not create a production route.
    """

    identity = checkout_identity()
    if identity["status"] != "VERIFIED":
        return "CHECKOUT_UNVERIFIED"
    commit = identity["commit"]
    tree = identity["tree"]
    if not _sha(commit) or not _sha(tree):
        return "CHECKOUT_UNVERIFIED"
    commit_document = _canonical_json(_COMMIT_PREFIX + commit)
    compare_document = _canonical_json(_COMPARE_PREFIX + commit)
    if commit_document is None or compare_document is None:
        return "ARTIFACT_AUTHORITY_UNAVAILABLE"
    return _contained(commit, tree, commit_document, compare_document)


def _sha(value: str) -> bool:
    return len(value) == 40 and all(character in "0123456789abcdef" for character in value)


def _contained(
    commit: str,
    tree: str,
    commit_document: dict[str, object],
    compare_document: dict[str, object],
) -> str:
    """Classify a GitHub commit document and a main comparison. No Git result."""

    if commit_document.get("sha") != commit:
        return "ARTIFACT_AUTHORITY_UNAVAILABLE"
    commit_body = commit_document.get("commit")
    if type(commit_body) is not dict:
        return "ARTIFACT_AUTHORITY_UNAVAILABLE"
    tree_body = commit_body.get("tree")
    if type(tree_body) is not dict or tree_body.get("sha") != tree:
        return "ARTIFACT_AUTHORITY_UNAVAILABLE"
    status = compare_document.get("status")
    ahead = compare_document.get("ahead_by")
    if type(status) is not str or type(ahead) is not int:
        return "ARTIFACT_AUTHORITY_UNAVAILABLE"
    if status in {"identical", "behind"} and ahead == 0:
        return "AUTHORIZED"
    if status in {"ahead", "behind", "diverged", "identical"}:
        return "ARTIFACT_NOT_INTEGRATED"
    return "ARTIFACT_AUTHORITY_UNAVAILABLE"


def _canonical_json(path: str) -> dict[str, object] | None:
    """Read one public GitHub JSON document. Another host or body is unavailable."""

    prefix = "/repos/agentAD25/swing-trading-automation/"
    if not path.startswith(prefix):
        return None
    context = ssl.create_default_context()
    connection = http.client.HTTPSConnection(_CANONICAL_HOST, timeout=20, context=context)
    try:
        connection.request(
            "GET",
            path,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": "swing-trading-automation-m13",
            },
        )
        response = connection.getresponse()
        peer = connection.sock.getpeercert() if connection.sock is not None else None
        if not _github_certificate(peer) or response.status != 200:
            response.read(1024)
            return None
        payload = response.read(2_000_000)
        if response.read(1) != b"":
            return None
    except (OSError, http.client.HTTPException, TimeoutError, ValueError):
        return None
    finally:
        connection.close()
    try:
        document = json.loads(payload.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        return None
    if type(document) is not dict:
        return None
    return document


def _github_certificate(peer: object) -> bool:
    if type(peer) is not dict:
        return False
    names = peer.get("subjectAltName")
    if type(names) is not tuple:
        return False
    for item in names:
        if type(item) is not tuple or len(item) != 2:
            continue
        kind, value = item
        if kind == "DNS" and type(value) is str and value in _CANONICAL_NAMES:
            return True
    return False


def requests_remaining(kind: str, spent: int) -> int:
    """Return the unused persistent-ledger count. A full ceiling remains zero."""

    ceiling = ACCOUNT_GET_CEILING if kind == "account" else BROKER_GET_CEILING
    if kind not in {"account", "broker"}:
        raise GrantError("READ_BUDGET_EXHAUSTED")
    if type(spent) is not int or isinstance(spent, bool) or spent < 0 or spent > ceiling:
        raise GrantError("READ_BUDGET_EXHAUSTED")
    if spent == ceiling:
        return 0
    read_budget_allowed(kind, spent)
    return ceiling - spent


def activation() -> tuple[str, VerifiedCampaign | None]:
    """Verify the published campaign.

    This does not reserve a ledger or open a network connection.
    """

    try:
        grant = authorize_campaign()
        confirm_campaign(grant)
    except GrantError as error:
        return error.reason, None
    return "VERIFIED", grant


def execute(command: str) -> dict[str, object]:
    """Run one operator command. Unknown commands and extra authority are refused."""

    if command not in COMMANDS:
        return _result("FAIL", "COMMAND_DENIED", live_read="NOT_RUN", broker_io="NOT_USED")
    if command == "rehearsal":
        return _rehearsal()
    if command == "postgres-rehearsal":
        return postgres_rehearsal()
    if command == "app-database":
        return _result(
            "NOT_RUN",
            "APPLICATION_AUTHENTICATION_ABSENT",
            live_read="NOT_RUN",
            broker_io="NOT_USED",
        )
    if command == "inspect":
        return _inspect()
    if command == "begin-session":
        return _begin_session()
    if command == "order":
        from swingtrade.alpaca_paper_attempt import submit_paper_order

        try:
            submit_paper_order()
        except GrantError as error:
            return _result("BLOCKED", error.reason, live_read="NOT_RUN", broker_io="NOT_USED")
        return _result("FAIL", "ORDER_STOP_ABSENT", live_read="NOT_RUN", broker_io="NOT_USED")
    identity = checkout_identity()
    if identity["status"] != "VERIFIED":
        return _result(
            "BLOCKED",
            "CHECKOUT_UNVERIFIED",
            live_read="NOT_RUN",
            broker_io="NOT_USED",
            commit=identity["commit"],
            tree=identity["tree"],
        )
    if command in {"preflight", "session"}:
        result = _preflight(identity, session_only=command == "session")
        result["artifact"] = artifact_authorization()
        return result
    if command == "budget":
        reason, grant = activation()
        if grant is None:
            return _result(
                "BLOCKED",
                reason,
                live_read="NOT_RUN",
                broker_io="NOT_USED",
                commit=identity["commit"],
                tree=identity["tree"],
            )
        return _budget(identity, grant)
    artifact = artifact_authorization()
    if artifact != "AUTHORIZED":
        return _result(
            "BLOCKED",
            artifact,
            live_read="NOT_RUN",
            broker_io="NOT_USED",
            commit=identity["commit"],
            tree=identity["tree"],
        )
    reason, grant = activation()
    if grant is None:
        return _result(
            "BLOCKED",
            reason,
            live_read="NOT_RUN",
            broker_io="NOT_USED",
            commit=identity["commit"],
            tree=identity["tree"],
        )
    if command == "budget":
        return _budget(identity, grant)
    if command == "init-broker-ledger":
        return _init_broker(identity)
    if command == "account":
        return _account(identity, grant)
    if command in {"clock", "asset", "orders", "positions"}:
        return _broker(identity, grant, command)
    return _reads(identity, grant)


def postgres_rehearsal() -> dict[str, object]:
    """Report the existing M11 grant without opening a connection or echoing a URL."""

    granted = os.environ.get("SWINGTRADE_M11_POSTGRES_GRANT") == "1"
    configured = bool(os.environ.get("SWINGTRADE_TEST_POSTGRES_URL"))
    if not granted or not configured:
        return _result(
            "NOT_RUN",
            "SWINGTRADE_M11_POSTGRES_GRANT",
            live_read="NOT_RUN",
            broker_io="NOT_USED",
            postgresql="NOT_CONNECTED",
        )
    return _result(
        "READY_TO_RUN",
        "M11_POSTGRES_GRANT_PRESENT",
        live_read="NOT_RUN",
        broker_io="NOT_USED",
        postgresql="NOT_CONNECTED",
    )


def publish(payload: dict[str, object]) -> str:
    """Encode one result. A forbidden field replaces the payload."""

    encoded = json.dumps(payload, sort_keys=True)
    if _leaks(encoded):
        return json.dumps(
            _result("FAIL", "REDACTION_REFUSED", live_read="NOT_RUN", broker_io="NOT_USED"),
            sort_keys=True,
        )
    return encoded


def main(argv: list[str] | None = None) -> int:
    """Print one sanitized JSON object and return the stage exit code."""

    arguments = list(sys.argv if argv is None else argv)
    if len(arguments) != 2:
        print(publish(_result("FAIL", "COMMAND_DENIED", live_read="NOT_RUN", broker_io="NOT_USED")))
        return 1
    result = execute(arguments[1])
    print(publish(result))
    status = result.get("status")
    if type(status) is not str:
        return 1
    return _EXIT.get(status, 1)


def _preflight(identity: dict[str, str], *, session_only: bool) -> dict[str, object]:
    reason, _grant = activation()
    result = _result(
        "PASS" if reason == "VERIFIED" else "BLOCKED",
        reason,
        live_read="NOT_RUN",
        broker_io="NOT_USED",
        commit=identity["commit"],
        tree=identity["tree"],
    )
    result["campaign"] = "VERIFIED" if reason == "VERIFIED" else reason
    result["session"] = "CURRENT" if reason == "VERIFIED" else reason
    result["windows_identity"] = "MATCH" if reason == "VERIFIED" else (
        reason if reason in _IDENTITY_REASONS else "NOT_CONFIRMED"
    )
    if session_only:
        result["command"] = "session"
    return result


def _budget(identity: dict[str, str], grant: VerifiedCampaign) -> dict[str, object]:
    account_spent, broker_spent = _spent_pair(grant)
    result = _result(
        "PASS",
        "BUDGET_OBSERVED",
        live_read="NOT_RUN",
        broker_io="NOT_USED",
        commit=identity["commit"],
        tree=identity["tree"],
    )
    result["account_budget_remaining"] = _remaining_field("account", account_spent)
    result["broker_budget_remaining"] = _remaining_field("broker", broker_spent)
    if isinstance(account_spent, str) or isinstance(broker_spent, str):
        result["status"] = "BLOCKED"
        result["reason"] = account_spent if isinstance(account_spent, str) else broker_spent
    return result


def _init_broker(identity: dict[str, str]) -> dict[str, object]:
    try:
        ledger = ensure_broker_read_ledger()
    except BrokerReadError as error:
        return _result(
            "BLOCKED",
            error.reason,
            live_read="NOT_RUN",
            broker_io="NOT_USED",
            commit=identity["commit"],
            tree=identity["tree"],
        )
    return _result(
        "PASS",
        ledger,
        live_read="NOT_RUN",
        broker_io="NOT_USED",
        commit=identity["commit"],
        tree=identity["tree"],
    )


def _account(identity: dict[str, str], grant: VerifiedCampaign) -> dict[str, object]:
    refusal = _budget_gate(identity, grant, account_needed=1, broker_needed=0)
    if refusal is not None:
        return refusal
    try:
        decision = read_paper_account()
    except AccountRuntimeError as error:
        return _result(
            "FAIL",
            error.reason,
            live_read="FAIL",
            broker_io="ATTEMPTED",
            commit=identity["commit"],
            tree=identity["tree"],
        )
    result = _accepted(identity, decision.reason, "account")
    result["account_match"] = (
        "MATCH" if decision.reason in {"ACCOUNT_OBSERVED", "ACCOUNT_NOT_READY"} else "REFUSED"
    )
    result["account_status"] = decision.reason
    result["trading_blocked"] = decision.reason != "ACCOUNT_OBSERVED"
    return result


def _broker(identity: dict[str, str], grant: VerifiedCampaign, route: str) -> dict[str, object]:
    refusal = _budget_gate(identity, grant, account_needed=0, broker_needed=1)
    if refusal is not None:
        return refusal
    try:
        decision = read_paper_broker(route)
    except BrokerReadError as error:
        return _result(
            "FAIL",
            error.reason,
            live_read="FAIL",
            broker_io="ATTEMPTED",
            commit=identity["commit"],
            tree=identity["tree"],
        )
    result = _accepted(identity, decision.reason, route)
    _apply_observation(result, route, decision)
    return result


def _reads(identity: dict[str, str], grant: VerifiedCampaign) -> dict[str, object]:
    refusal = _budget_gate(identity, grant, account_needed=1, broker_needed=4)
    if refusal is not None:
        return refusal
    steps: dict[str, dict[str, object]] = {}
    account = _account(identity, grant)
    steps["account"] = account
    sequence = ("clock", "asset", "orders", "positions")
    if _continues("account", account):
        for route in sequence:
            step = _broker(identity, grant, route)
            steps[route] = step
            if not _continues(route, step):
                break
    return _sequence_result(identity, steps)


def _continues(route: str, step: dict[str, object]) -> bool:
    if step.get("status") != "PASS":
        return False
    reason = step.get("reason")
    if route == "account":
        return reason == "ACCOUNT_OBSERVED"
    if route == "clock":
        return reason in {"CLOCK_OPEN", "CLOCK_CLOSED"}
    if route == "asset":
        return reason == "ASSET_OBSERVED"
    if route == "orders":
        return reason == "ORDERS_OBSERVED" and step.get("position_state") is None
    if route == "positions":
        return (
            reason in {"POSITIONS_FLAT", "POSITIONS_OBSERVED"}
            and step.get("position_state") != "UNEXPECTED_ACCOUNT_POSITION"
        )
    return False


def _sequence_result(
    identity: dict[str, str], steps: dict[str, dict[str, object]]
) -> dict[str, object]:
    failed = ""
    for name in ("account", "clock", "asset", "orders", "positions"):
        step = steps.get(name)
        if step is None or not _continues(name, step):
            failed = name
            break
    clock = steps.get("clock", {})
    market = clock.get("market_clock", "")
    if market == "" and clock.get("reason") == "CLOCK_CLOSED":
        market = "CLOSED"
    if market == "" and clock.get("reason") == "CLOCK_OPEN":
        market = "OPEN"
    observed = failed == ""
    attempted = any(
        step.get("broker_io") in {"ATTEMPTED", "PERFORMED"} for step in steps.values()
    )
    if observed:
        status, live_read, broker_io = "PASS", "PASS", "PERFORMED"
    elif attempted:
        status, live_read, broker_io = "FAIL", "FAIL", "ATTEMPTED"
    else:
        status, live_read, broker_io = "BLOCKED", "NOT_RUN", "NOT_USED"
    result = _result(
        status,
        "READS_OBSERVED" if observed else failed,
        live_read=live_read,
        broker_io=broker_io,
        commit=identity["commit"],
        tree=identity["tree"],
    )
    result["steps"] = steps
    result["market_clock"] = market
    result["trading_ready"] = False
    return result


def _inspect() -> dict[str, object]:
    publication, session = inspect_installed_publication()
    status = "PASS" if publication == "PUBLICATION_VERIFIED" else "BLOCKED"
    result = _result(status, publication, live_read="NOT_RUN", broker_io="NOT_USED")
    result["campaign"] = publication
    result["session"] = session
    result["artifact"] = artifact_authorization()
    return result


def _begin_session() -> dict[str, object]:
    try:
        reason = begin_attended_session()
    except GrantError as error:
        return _result("BLOCKED", error.reason, live_read="NOT_RUN", broker_io="NOT_USED")
    return _result("PASS", reason, live_read="NOT_RUN", broker_io="NOT_USED")


def _budget_gate(
    identity: dict[str, str],
    grant: VerifiedCampaign,
    *,
    account_needed: int,
    broker_needed: int,
) -> dict[str, object] | None:
    account_spent, broker_spent = _spent_pair(grant)
    if isinstance(account_spent, str):
        return _result(
            "BLOCKED",
            account_spent,
            live_read="NOT_RUN",
            broker_io="NOT_USED",
            commit=identity["commit"],
            tree=identity["tree"],
        )
    if isinstance(broker_spent, str):
        return _result(
            "BLOCKED",
            broker_spent,
            live_read="NOT_RUN",
            broker_io="NOT_USED",
            commit=identity["commit"],
            tree=identity["tree"],
        )
    try:
        account_left = requests_remaining("account", account_spent)
        broker_left = requests_remaining("broker", broker_spent)
    except GrantError as error:
        return _result(
            "BLOCKED",
            error.reason,
            live_read="NOT_RUN",
            broker_io="NOT_USED",
            commit=identity["commit"],
            tree=identity["tree"],
        )
    if account_left < account_needed or broker_left < broker_needed:
        return _result(
            "BLOCKED",
            "READ_BUDGET_EXHAUSTED",
            live_read="NOT_RUN",
            broker_io="NOT_USED",
            commit=identity["commit"],
            tree=identity["tree"],
        )
    return None


def _spent_pair(grant: VerifiedCampaign) -> tuple[int | str, int | str]:
    try:
        root = program_data_directory()
    except GrantError as error:
        return error.reason, error.reason
    account_dir = root / "swing-trading" / "alpaca-paper-account-read" / grant.ledger_id
    broker_dir = root / "swing-trading" / "alpaca-paper-broker-read" / BROKER_LEDGER_ID
    return _spent(account_dir, grant), _spent(broker_dir, _BrokerGrant(grant))


def _spent(directory: Path, grant: BudgetGrant) -> int | str:
    try:
        return BoundLedger(directory).spent(grant, datetime.now(UTC))
    except BudgetError as error:
        return error.reason


def _remaining_field(kind: str, spent: int | str) -> int | None:
    if isinstance(spent, str):
        return None
    try:
        return requests_remaining(kind, spent)
    except GrantError:
        return None


def _accepted(identity: dict[str, str], reason: str, command: str) -> dict[str, object]:
    result = _result(
        "PASS",
        reason,
        live_read="PASS",
        broker_io="PERFORMED",
        commit=identity["commit"],
        tree=identity["tree"],
    )
    result["command"] = command
    return result


def _apply_observation(
    result: dict[str, object], route: str, decision: BrokerReadDecision
) -> None:
    observation = decision.observation
    if route == "clock" and type(observation) is ClockObservation:
        result["market_clock"] = "OPEN" if observation.is_open else "CLOSED"
    elif route == "asset" and type(observation) is AssetObservation:
        result["asset_symbol"] = observation.symbol
        result["asset_tradable"] = observation.tradable
        result["asset_active"] = observation.active
    elif route == "orders" and type(observation) is OrdersObservation:
        result["open_order_count"] = sum(1 for item in observation.orders if item.open_order)
        result["campaign_owned_inventory"] = False
    elif route == "positions" and type(observation) is PositionsObservation:
        result["aapl_quantity"] = format(observation.qty, "f")
        result["campaign_owned_inventory"] = False
        if observation.unexpected:
            result["position_state"] = "UNEXPECTED_ACCOUNT_POSITION"
        elif observation.flat:
            result["position_state"] = "EMPTY_ACCOUNT_POSITION"
        else:
            result["position_state"] = "ACCOUNT_POSITION_PRESENT"
    result["account_position_is_campaign_inventory"] = False


def _rehearsal() -> dict[str, object]:
    root = str(repo_root())
    if root not in sys.path:
        sys.path.insert(0, root)
    from tests.unit.test_alpaca_paper_m13_rehearsal import execute_synthetic_rehearsal

    return execute_synthetic_rehearsal()


def _result(
    status: str,
    reason: str,
    *,
    live_read: str,
    broker_io: str,
    commit: str = "",
    tree: str = "",
    postgresql: str = "NOT_USED",
) -> dict[str, object]:
    payload: dict[str, object] = {
        "broker_io": broker_io,
        "commit": commit,
        "executed_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "live_read": live_read,
        "postgresql": postgresql,
        "reason": reason,
        "status": status,
        "tree": tree,
    }
    payload.update(_GATES)
    return payload


def _git(root: Path, args: list[str]) -> str | None:
    completed = subprocess.run(
        ["git", "-C", str(root), *args],
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        return None
    return completed.stdout.strip()


def _leaks(encoded: str) -> bool:
    markers = (
        "APCA-API",
        "account_number",
        "BEGIN PRIVATE",
        "PAPER_SECRET",
        "swing-trading/lane2/alpaca/paper/secret",
    )
    return any(marker in encoded for marker in markers)


if __name__ == "__main__":
    raise SystemExit(main())
