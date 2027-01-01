"""Immutable historical PAPER identity recovery. LIVE remains denied.

Current-day prices, sessions, and runtime clocks are never substituted for a
committed admission. Recovery loads the durable writer document, recomputes
the accepted digest from those stored economics, and fails closed on any
mismatch. This module does not write, submit, or rewrite history.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select, text

from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import (
    IDENTITY_ALGORITHM,
    ApprovedOrder,
    accepted_writer_digest,
    identities,
    instruction_identity,
    recover_committed_lifecycle,
)
from swingtrade.alpaca_paper_order_sim import broker_client_order_id
from swingtrade.domain import ExecutionMode
from swingtrade.execution_ledger_paper import AUTHORIZED_ENVIRONMENT, PAPER_MODE, PaperIntent
from swingtrade.persistence import IdempotencyRow, OrderIntentRow, canonical_decimal

_UNRESOLVED = frozenset({"UNKNOWN", "ACKNOWLEDGED", "ADMITTED", "SUBMISSION_NOTED", "NONE"})
_TERMINAL = frozenset({"FILL", "REJECTED"})
_DRY_RUN_MODE = ExecutionMode.DRY_RUN.value
_DRY_RUN_KEYS = frozenset(
    {
        "decision_id",
        "idempotency_key",
        "instrument_id",
        "intent_id",
        "mode",
        "quantity",
        "run_id",
        "side",
    }
)
_PAPER_ONLY_KEYS = frozenset(
    {
        "account_binding",
        "account_namespace",
        "admission_key",
        "campaign_binding",
        "campaign_id",
        "client_order_id",
        "correlation_id",
        "daily_risk_id",
        "environment",
        "session_id",
    }
)
_QUARANTINED_INSTRUCTION = "direct_aapl_test_a"
_STUB_KEYS = frozenset({"mode"})
_DIGEST_HEX = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True)
class HistoricalRecovery:
    """Authenticated original admission identity and committed lifecycle."""

    instruction_id: str
    campaign_id: str
    account_id: str
    track: str
    provenance_id: str
    order: ApprovedOrder
    intent: PaperIntent
    digest: str
    broker_client_order_id: str
    release_id: str
    economic_digest: str
    recovered: object


def recover_historical_instruction(
    *,
    ledger: object,
    connection: object,
    instruction_id: str,
    campaign_id: str,
    account_id: str,
    track: str = "DIRECT_AAPL",
    provenance_id: str = "direct_aapl",
    expected_limit: Decimal | None = None,
    expected_daily_risk_id: str | None = None,
    expected_digest: str | None = None,
    expected_release_id: str | None = None,
    session_id: str = "historical-recovery",
) -> HistoricalRecovery:
    """Recover one original committed identity. Guessing is refused."""

    if instruction_id in {"", "direct_aapl_test_a"}:
        raise GrantError("HISTORICAL_TEST_A_QUARANTINED")
    if track == "STATSEDGE" and provenance_id in {"", "direct_aapl"}:
        provenance_id = _statsedge_provenance(
            connection, ledger, instruction_id, campaign_id, account_id
        )
    intent_id = _intent_id_for(
        instruction_id=instruction_id,
        campaign_id=campaign_id,
        account_id=account_id,
        track=track,
        provenance_id=provenance_id,
        session_id=session_id,
    )
    document = load_durable_admission(connection, intent_id, ledger=ledger)
    if document is None:
        raise GrantError("HISTORICAL_IDENTITY_MISSING")
    intent = intent_from_admission(document)
    digest = verify_admission_digest(document, intent)
    _require_campaign_account(intent, campaign_id, account_id)
    binding = find_consume_binding_by_intent(connection, intent.intent_id, ledger=ledger)
    stop_price, take_profit_limit = _protection_from_binding(binding)
    order = order_from_admission(
        intent,
        instruction_id=instruction_id,
        campaign_id=campaign_id,
        account_id=account_id,
        track=track,
        provenance_id=provenance_id,
        session_id=session_id,
        stop_price=stop_price,
        take_profit_limit=take_profit_limit,
    )
    recomputed_id = identities(order)[0].intent_id
    if recomputed_id != intent.intent_id:
        raise GrantError("HISTORICAL_IDENTITY_MISMATCH")
    if expected_limit is not None and intent.limit_price != expected_limit:
        raise GrantError("HISTORICAL_LIMIT_MISMATCH")
    if expected_daily_risk_id is not None and intent.daily_risk_id != expected_daily_risk_id:
        raise GrantError("HISTORICAL_DAY_MISMATCH")
    if expected_digest is not None and expected_digest != digest:
        raise GrantError("HISTORICAL_DIGEST_MISMATCH")
    release_id, economic_digest = _bind_release(
        connection,
        ledger,
        intent=intent,
        order=order,
        instruction_id=instruction_id,
        expected_release_id=expected_release_id,
    )
    recovered = recover_committed_lifecycle(ledger, connection, intent.intent_id, digest)  # type: ignore[arg-type]
    stored_client = str(getattr(recovered, "client_order_id", "") or "")
    if stored_client and stored_client != intent.client_order_id:
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    return HistoricalRecovery(
        instruction_id=instruction_id,
        campaign_id=campaign_id,
        account_id=account_id,
        track=track,
        provenance_id=provenance_id,
        order=order,
        intent=intent,
        digest=digest,
        broker_client_order_id=broker_client_order_id(instruction_identity(order)),
        release_id=release_id,
        economic_digest=economic_digest,
        recovered=recovered,
    )


def recover_historical_admission(
    *,
    ledger: object,
    connection: object,
    intent_id: str,
    campaign_id: str,
    account_id: str,
    instruction_id: str = "",
    session_id: str = "historical-recovery",
) -> HistoricalRecovery:
    """Recover one durable admission by intent identity."""

    document = load_durable_admission(connection, intent_id, ledger=ledger)
    if document is None:
        raise GrantError("HISTORICAL_IDENTITY_MISSING")
    intent = intent_from_admission(document)
    digest = verify_admission_digest(document, intent)
    _require_campaign_account(intent, campaign_id, account_id)
    track, provenance_id, bound_instruction = _instruction_binding(
        connection, ledger, intent, instruction_id
    )
    if bound_instruction and bound_instruction != intent.intent_id:
        return recover_historical_instruction(
            ledger=ledger,
            connection=connection,
            instruction_id=bound_instruction,
            campaign_id=campaign_id,
            account_id=account_id,
            track=track,
            provenance_id=provenance_id,
            session_id=session_id,
        )
    recovered = recover_committed_lifecycle(ledger, connection, intent.intent_id, digest)  # type: ignore[arg-type]
    binding = find_consume_binding_by_intent(connection, intent.intent_id, ledger=ledger)
    stop_price, take_profit_limit = _protection_from_binding(binding)
    order = order_from_admission(
        intent,
        instruction_id=bound_instruction or intent.intent_id,
        campaign_id=campaign_id,
        account_id=account_id,
        track=track,
        provenance_id=provenance_id if track == "STATSEDGE" else "direct_aapl",
        session_id=session_id,
        stop_price=stop_price,
        take_profit_limit=take_profit_limit,
    )
    return HistoricalRecovery(
        instruction_id=bound_instruction or intent.intent_id,
        campaign_id=campaign_id,
        account_id=account_id,
        track=track,
        provenance_id=provenance_id,
        order=order,
        intent=intent,
        digest=digest,
        broker_client_order_id=(
            broker_client_order_id(instruction_identity(order))
            if bound_instruction and bound_instruction != intent.intent_id
            else ""
        ),
        release_id="",
        economic_digest="",
        recovered=recovered,
    )


def list_campaign_sell_recoveries(
    *,
    ledger: object,
    connection: object,
    campaign_id: str,
    account_id: str,
    exclude_instruction_id: str = "",
) -> tuple[HistoricalRecovery, ...]:
    """Return every authenticated campaign SELL. Incomplete recovery fails closed."""

    found: list[HistoricalRecovery] = []
    for document in list_durable_admissions(connection, ledger=ledger):
        intent = intent_from_admission(document)
        if intent.side != "SELL":
            continue
        if intent.campaign_binding != hashlib.sha256(campaign_id.encode()).hexdigest():
            continue
        if intent.account_binding != hashlib.sha256(account_id.encode()).hexdigest():
            continue
        if _quarantined_campaign_intent(connection, ledger, intent.intent_id):
            continue
        recovered = recover_historical_admission(
            ledger=ledger,
            connection=connection,
            intent_id=intent.intent_id,
            campaign_id=campaign_id,
            account_id=account_id,
        )
        if recovered.instruction_id in {exclude_instruction_id, _QUARANTINED_INSTRUCTION}:
            continue
        found.append(recovered)
    return tuple(found)


def list_unresolved_campaign_recoveries(
    *,
    ledger: object,
    connection: object,
    campaign_id: str,
    account_id: str,
) -> tuple[HistoricalRecovery, ...]:
    """Return durable campaign orders that still require reconciliation."""

    found: list[HistoricalRecovery] = []
    for document in list_durable_admissions(connection, ledger=ledger):
        intent = intent_from_admission(document)
        if intent.campaign_binding != hashlib.sha256(campaign_id.encode()).hexdigest():
            continue
        if intent.account_binding != hashlib.sha256(account_id.encode()).hexdigest():
            continue
        if _quarantined_campaign_intent(connection, ledger, intent.intent_id):
            continue
        recovered = recover_historical_admission(
            ledger=ledger,
            connection=connection,
            intent_id=intent.intent_id,
            campaign_id=campaign_id,
            account_id=account_id,
        )
        if recovered.instruction_id == _QUARANTINED_INSTRUCTION:
            continue
        outcome = str(getattr(recovered.recovered, "outcome", "NONE"))
        attempt = str(getattr(recovered.recovered, "attempt_state", "") or "")
        if outcome == "ACKNOWLEDGED" or (
            attempt in {"EXCLUSIVE", "SUBMISSION_NOTED"} and outcome not in _TERMINAL
        ):
            found.append(recovered)
    return tuple(found)


def load_durable_admission(
    connection: object, intent_id: str, *, ledger: object | None = None
) -> dict[str, Any] | None:
    """Read one committed admission document. This does not write."""

    loader = getattr(ledger, "load_admission", None) if ledger is not None else None
    if callable(loader):
        stored = loader(connection, intent_id)
        return stored if isinstance(stored, dict) else None
    connection_loader = getattr(connection, "load_admission", None)
    if callable(connection_loader):
        stored = connection_loader(intent_id)
        return stored if isinstance(stored, dict) else None
    return _load_postgres_admission(connection, intent_id)


def list_durable_admissions(
    connection: object, *, ledger: object | None = None
) -> tuple[dict[str, Any], ...]:
    """Read committed admission documents. This does not write."""

    listing = getattr(ledger, "list_admissions", None) if ledger is not None else None
    if callable(listing):
        rows = listing(connection)
        return tuple(row for row in rows if isinstance(row, dict))
    connection_listing = getattr(connection, "list_admissions", None)
    if callable(connection_listing):
        rows = connection_listing()
        return tuple(row for row in rows if isinstance(row, dict))
    return _list_postgres_admissions(connection)


def intent_from_admission(document: Mapping[str, Any]) -> PaperIntent:
    """Rebuild the writer intent from one stored admission document."""

    try:
        quantity = Decimal(str(document["quantity"]))
        limit_text = str(document.get("limit_price") or "")
        limit_price = None if limit_text == "" else Decimal(limit_text)
    except (InvalidOperation, KeyError, TypeError, ValueError):
        raise GrantError("HISTORICAL_IDENTITY_MALFORMED") from None
    required = (
        "intent_id",
        "decision_id",
        "instrument_id",
        "symbol",
        "side",
        "client_order_id",
        "campaign_id",
        "campaign_binding",
        "account_namespace",
        "account_binding",
        "session_id",
        "daily_risk_id",
        "correlation_id",
        "environment",
    )
    if any(type(document.get(name)) is not str or document.get(name) == "" for name in required):
        raise GrantError("HISTORICAL_IDENTITY_MALFORMED")
    if document.get("environment") != AUTHORIZED_ENVIRONMENT:
        raise GrantError("HOST_DENIED")
    if document.get("mode") not in {None, PAPER_MODE}:
        raise GrantError("HISTORICAL_IDENTITY_MALFORMED")
    return PaperIntent(
        intent_id=str(document["intent_id"]),
        decision_id=str(document["decision_id"]),
        instrument_id=str(document["instrument_id"]),
        symbol=str(document["symbol"]),
        side=str(document["side"]),
        quantity=quantity,
        limit_price=limit_price,
        client_order_id=str(document["client_order_id"]),
        campaign_id=str(document["campaign_id"]),
        campaign_binding=str(document["campaign_binding"]),
        account_namespace=str(document["account_namespace"]),
        account_binding=str(document["account_binding"]),
        session_id=str(document["session_id"]),
        daily_risk_id=str(document["daily_risk_id"]),
        correlation_id=str(document["correlation_id"]),
        environment=str(document["environment"]),
        order_type=str(document.get("order_type") or "limit"),
        time_in_force=str(document.get("time_in_force") or "day"),
        source_fingerprint=str(document.get("source_fingerprint") or ""),
    )


def verify_admission_digest(document: Mapping[str, Any], intent: PaperIntent) -> str:
    """Recompute the accepted digest. A matching row alone is not trusted."""

    stored = str(document.get("digest") or "")
    recomputed = accepted_writer_digest(intent)
    if stored == "" or stored != recomputed:
        raise GrantError("HISTORICAL_DIGEST_MISMATCH")
    return recomputed


def order_from_admission(
    intent: PaperIntent,
    *,
    instruction_id: str,
    campaign_id: str,
    account_id: str,
    track: str,
    provenance_id: str,
    session_id: str,
    stop_price: Decimal | None = None,
    take_profit_limit: Decimal | None = None,
) -> ApprovedOrder:
    """Rebuild approved terms from stored economics. Current prices are unused."""

    order_type = "LIMIT" if intent.order_type == "limit" else intent.order_type.upper()
    time_in_force = "DAY" if intent.time_in_force == "day" else intent.time_in_force.upper()
    if order_type == "MARKET":
        if intent.limit_price is not None or intent.side != "SELL":
            raise GrantError("ORDER_TYPE_REJECTED")
    elif intent.limit_price is None:
        raise GrantError("LIMIT_PRICE_REJECTED")
    return ApprovedOrder(
        symbol=intent.symbol,
        side=intent.side,
        quantity=intent.quantity,
        limit_price=intent.limit_price,
        order_type=order_type,
        time_in_force=time_in_force,
        campaign_id=campaign_id,
        account_id=account_id,
        session_id=session_id,
        host="paper-api.alpaca.markets",
        track=track,
        provenance_id=provenance_id,
        instruction_id=instruction_id,
        identity_algorithm=IDENTITY_ALGORITHM,
        stop_price=stop_price,
        take_profit_limit=take_profit_limit,
    )


def _protection_from_binding(
    binding: dict[str, object] | None,
) -> tuple[Decimal | None, Decimal | None]:
    if binding is None:
        return None, None
    stop_raw = str(binding.get("stop_loss") or "")
    target_raw = str(binding.get("take_profit") or "")
    if stop_raw == "" and target_raw == "":
        return None, None
    if stop_raw == "" or target_raw == "":
        raise GrantError("PROTECTION_INCOMPLETE")
    return Decimal(stop_raw), Decimal(target_raw)


def admission_document_from_intent(intent: PaperIntent, digest: str) -> dict[str, Any]:
    """Return the stored economic document used by digest-faithful fixtures."""

    limit = "" if intent.limit_price is None else canonical_decimal(intent.limit_price)
    return {
        "account_binding": intent.account_binding,
        "account_namespace": intent.account_namespace,
        "campaign_binding": intent.campaign_binding,
        "campaign_id": intent.campaign_id,
        "client_order_id": intent.client_order_id,
        "correlation_id": intent.correlation_id,
        "daily_risk_id": intent.daily_risk_id,
        "decision_id": intent.decision_id,
        "digest": digest,
        "environment": intent.environment,
        "instrument_id": intent.instrument_id,
        "intent_id": intent.intent_id,
        "limit_price": limit,
        "mode": PAPER_MODE,
        "order_type": intent.order_type,
        "quantity": canonical_decimal(intent.quantity),
        "session_id": intent.session_id,
        "side": intent.side,
        "source_fingerprint": intent.source_fingerprint,
        "symbol": intent.symbol,
        "time_in_force": intent.time_in_force,
    }


def observed_trading_identity(campaign_id: str, observed_at: datetime) -> str:
    """Return the daily risk identity for one campaign trading day."""

    from swingtrade.alpaca_paper_lifecycle import approved_test_order
    from swingtrade.alpaca_paper_lifecycle import identities as current_identities

    order = approved_test_order(
        limit_price=Decimal("1"),
        campaign_id=campaign_id,
        account_id="historical-day",
        session_id="historical-day",
        instruction_id="historical_day_probe",
    )
    intent, _identity, _broker = current_identities(order, observed_at=observed_at)
    return intent.daily_risk_id


def _intent_id_for(
    *,
    instruction_id: str,
    campaign_id: str,
    account_id: str,
    track: str,
    provenance_id: str,
    session_id: str,
) -> str:
    order = ApprovedOrder(
        symbol="AAPL",
        side="BUY",
        quantity=Decimal("1"),
        limit_price=Decimal("1"),
        order_type="LIMIT",
        time_in_force="DAY",
        campaign_id=campaign_id,
        account_id=account_id,
        session_id=session_id,
        host="paper-api.alpaca.markets",
        track=track,
        provenance_id=provenance_id,
        instruction_id=instruction_id,
    )
    intent, _identity, _broker = identities(order)
    return intent.intent_id


def _require_campaign_account(intent: PaperIntent, campaign_id: str, account_id: str) -> None:
    if intent.campaign_binding != hashlib.sha256(campaign_id.encode()).hexdigest():
        raise GrantError("RELEASE_CAMPAIGN_MISMATCH")
    if intent.account_binding != hashlib.sha256(account_id.encode()).hexdigest():
        raise GrantError("ACCOUNT_MISMATCH")


def _statsedge_provenance(
    connection: object,
    ledger: object,
    instruction_id: str,
    campaign_id: str,
    account_id: str,
) -> str:
    binding = find_consume_binding(connection, instruction_id, ledger=ledger)
    if binding is None:
        raise GrantError("HISTORICAL_IDENTITY_MISSING")
    intent_id = str(binding.get("intent_id") or "")
    document = load_durable_admission(connection, intent_id, ledger=ledger)
    if document is None:
        raise GrantError("HISTORICAL_IDENTITY_MISSING")
    fingerprint = str(document.get("source_fingerprint") or "")
    if len(fingerprint) != 64:
        raise GrantError("PROVENANCE_REJECTED")
    intent = intent_from_admission(document)
    _require_campaign_account(intent, campaign_id, account_id)
    return fingerprint


def _instruction_binding(
    connection: object,
    ledger: object,
    intent: PaperIntent,
    instruction_id: str,
) -> tuple[str, str, str]:
    fingerprint = intent.source_fingerprint
    track = "STATSEDGE" if fingerprint else "DIRECT_AAPL"
    provenance = fingerprint if fingerprint else "direct_aapl"
    if instruction_id:
        return track, provenance, instruction_id
    binding = find_consume_binding_by_intent(connection, intent.intent_id, ledger=ledger)
    if binding is None:
        return track, provenance, instruction_id
    bound = str(binding.get("instruction_id") or "")
    if bound in {"", "direct_aapl_test_a"}:
        raise GrantError("HISTORICAL_TEST_A_QUARANTINED")
    return track, provenance, bound


def _bind_release(
    connection: object,
    ledger: object,
    *,
    intent: PaperIntent,
    order: ApprovedOrder,
    instruction_id: str,
    expected_release_id: str | None,
) -> tuple[str, str]:
    from swingtrade.alpaca_paper_lifecycle import economic_identity

    economic = economic_identity(order)
    binding = find_consume_binding_by_intent(connection, intent.intent_id, ledger=ledger)
    if binding is None:
        if expected_release_id:
            raise GrantError("HISTORICAL_RELEASE_MISSING")
        return "", economic
    if str(binding.get("instruction_id") or "") != instruction_id:
        raise GrantError("RELEASE_INSTRUCTION_MISMATCH")
    if str(binding.get("intent_id") or "") != intent.intent_id:
        raise GrantError("RELEASE_INSTRUCTION_MISMATCH")
    if str(binding.get("economic_digest") or "") != economic:
        raise GrantError("RELEASE_ECONOMICS_MISMATCH")
    if str(binding.get("client_order_id") or "") not in {
        intent.client_order_id,
        broker_client_order_id(instruction_identity(order)),
    }:
        raise GrantError("BROKER_IDENTITY_CONFLICT")
    release_id = str(binding.get("release_id") or "")
    if expected_release_id is not None and expected_release_id != release_id:
        raise GrantError("RELEASE_ECONOMICS_MISMATCH")
    campaign = str(binding.get("campaign_id") or "")
    if campaign not in {order.campaign_id, intent.campaign_id}:
        raise GrantError("RELEASE_CAMPAIGN_MISMATCH")
    return release_id, economic


def find_consume_binding(
    connection: object, instruction_id: str, *, ledger: object | None = None
) -> dict[str, Any] | None:
    """Return the durable consume binding for one instruction, if present."""

    matches = [
        row
        for row in list_consume_records(connection, ledger=ledger)
        if str(row.get("instruction_id") or "") == instruction_id
    ]
    if not matches:
        return None
    if len(matches) > 1:
        raise GrantError("RELEASE_STORE_CONFLICT")
    return matches[0]


def find_consume_binding_by_intent(
    connection: object, intent_id: str, *, ledger: object | None = None
) -> dict[str, Any] | None:
    """Return the durable consume binding for one intent, if present."""

    matches = [
        row
        for row in list_consume_records(connection, ledger=ledger)
        if str(row.get("intent_id") or "") == intent_id
    ]
    if not matches:
        return None
    if len(matches) > 1:
        raise GrantError("RELEASE_STORE_CONFLICT")
    return matches[0]


def list_consume_records(
    connection: object, *, ledger: object | None = None
) -> tuple[dict[str, Any], ...]:
    """Read durable release-consume records. This does not write."""

    listing = getattr(ledger, "list_consume_records", None) if ledger is not None else None
    if callable(listing):
        rows = listing(connection)
        return tuple(row for row in rows if isinstance(row, dict))
    connection_listing = getattr(connection, "list_consume_records", None)
    if callable(connection_listing):
        rows = connection_listing()
        return tuple(row for row in rows if isinstance(row, dict))
    return _list_postgres_consume_records(connection)


def classify_durable_intent_row(mapping: Mapping[str, Any]) -> str:
    """Classify one durable intent row. Ambiguous modes fail closed."""

    intent_id = mapping.get("intent_id")
    payload = mapping.get("canonical_intent")
    observation = mapping.get("canonical_observation")
    if type(intent_id) is not str or intent_id == "":
        raise GrantError("HISTORICAL_IDENTITY_MALFORMED")
    if not isinstance(payload, dict):
        raise GrantError("HISTORICAL_IDENTITY_MALFORMED")
    mode = payload.get("mode")
    if mode == PAPER_MODE:
        if observation is not None and (
            not isinstance(observation, dict) or observation.get("mode") not in {None, PAPER_MODE}
        ):
            raise GrantError("HISTORICAL_IDENTITY_MALFORMED")
        return PAPER_MODE
    if mode == _DRY_RUN_MODE:
        if _valid_dry_run_payload(payload, intent_id):
            if isinstance(observation, dict) and observation.get("mode") == PAPER_MODE:
                raise GrantError("HISTORICAL_IDENTITY_MALFORMED")
            return _DRY_RUN_MODE
        if _valid_preservation_dry_run_stub(mapping, payload, observation, intent_id):
            return _DRY_RUN_MODE
        raise GrantError("HISTORICAL_IDENTITY_MALFORMED")
    raise GrantError("HISTORICAL_IDENTITY_MALFORMED")


def _valid_dry_run_payload(payload: Mapping[str, Any], intent_id: str) -> bool:
    """Return True only for the accepted non-economic DRY_RUN row contract."""

    if set(payload) != _DRY_RUN_KEYS:
        return False
    if any(name in payload for name in _PAPER_ONLY_KEYS):
        return False
    if payload.get("mode") != _DRY_RUN_MODE or payload.get("intent_id") != intent_id:
        return False
    return all(type(payload.get(name)) is str and payload.get(name) != "" for name in _DRY_RUN_KEYS)


def _valid_preservation_dry_run_stub(
    mapping: Mapping[str, Any],
    payload: Mapping[str, Any],
    observation: object,
    intent_id: str,
) -> bool:
    """Accept only the Lane 4 preservation stub: mode-only DRY_RUN intent and observation."""

    if set(payload) != _STUB_KEYS or payload.get("mode") != _DRY_RUN_MODE:
        return False
    if any(name in payload for name in _PAPER_ONLY_KEYS):
        return False
    if type(intent_id) is not str or intent_id == "":
        return False
    if not isinstance(observation, dict) or set(observation) != _STUB_KEYS:
        return False
    if observation.get("mode") != _DRY_RUN_MODE:
        return False
    digest = mapping.get("input_digest")
    return type(digest) is str and _DIGEST_HEX.fullmatch(digest) is not None


def _quarantined_campaign_intent(connection: object, ledger: object, intent_id: str) -> bool:
    """Historical Test A stays quarantined and is not campaign inventory."""

    binding = find_consume_binding_by_intent(connection, intent_id, ledger=ledger)
    if binding is None:
        return False
    return str(binding.get("instruction_id") or "") == _QUARANTINED_INSTRUCTION


def _load_postgres_admission(connection: object, intent_id: str) -> dict[str, Any] | None:
    execute = getattr(connection, "execute", None)
    if not callable(execute):
        return None
    try:
        row = execute(
            select(OrderIntentRow).where(OrderIntentRow.intent_id == intent_id)
        ).one_or_none()
    except Exception:
        raise GrantError("COMMIT_UNCONFIRMED") from None
    if row is None:
        return None
    mapping = getattr(row, "_mapping", row)
    if not isinstance(mapping, Mapping):
        raise GrantError("HISTORICAL_IDENTITY_MALFORMED")
    payload = mapping.get("canonical_intent")
    if classify_durable_intent_row(mapping) != PAPER_MODE:
        raise GrantError("HISTORICAL_IDENTITY_MALFORMED")
    if not isinstance(payload, dict):
        raise GrantError("HISTORICAL_IDENTITY_MALFORMED")
    key = payload.get("admission_key")
    if type(key) is not str:
        raise GrantError("HISTORICAL_IDENTITY_MALFORMED")
    stored = _load_idempotency(connection, key)
    row_digest = mapping.get("input_digest") if hasattr(mapping, "get") else None
    if stored is None:
        raise GrantError("COMMIT_UNCONFIRMED")
    if type(row_digest) is str and stored.get("digest") != row_digest:
        raise GrantError("HISTORICAL_DIGEST_MISMATCH")
    return stored


def _list_postgres_admissions(connection: object) -> tuple[dict[str, Any], ...]:
    execute = getattr(connection, "execute", None)
    if not callable(execute):
        return ()
    try:
        rows = execute(select(OrderIntentRow)).all()
    except Exception:
        raise GrantError("COMMIT_UNCONFIRMED") from None
    documents: list[dict[str, Any]] = []
    for row in rows:
        mapping = getattr(row, "_mapping", row)
        if not isinstance(mapping, Mapping):
            raise GrantError("HISTORICAL_IDENTITY_MALFORMED")
        kind = classify_durable_intent_row(mapping)
        if kind == _DRY_RUN_MODE:
            intent_id = mapping.get("intent_id") if hasattr(mapping, "get") else None
            if type(intent_id) is not str or intent_id == "":
                raise GrantError("HISTORICAL_IDENTITY_MALFORMED")
            if _dry_run_has_economic_linkage(connection, intent_id):
                raise GrantError("HISTORICAL_IDENTITY_MALFORMED")
            continue
        intent_id = mapping.get("intent_id") if hasattr(mapping, "get") else None
        if type(intent_id) is not str or intent_id == "":
            raise GrantError("HISTORICAL_IDENTITY_MALFORMED")
        stored = _load_postgres_admission(connection, intent_id)
        if stored is None:
            raise GrantError("COMMIT_UNCONFIRMED")
        documents.append(stored)
    return tuple(documents)


def _list_postgres_consume_records(connection: object) -> tuple[dict[str, Any], ...]:
    execute = getattr(connection, "execute", None)
    if not callable(execute):
        return ()
    try:
        rows = execute(text("SELECT canonical_result FROM idempotency_records")).scalars().all()
    except Exception:
        raise GrantError("COMMIT_UNCONFIRMED") from None
    records: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            raise GrantError("COMMIT_UNCONFIRMED")
        kind = row.get("kind")
        if kind == "paper_release_consume":
            records.append(row)
            continue
        if "release_id" in row and "instruction_id" in row:
            raise GrantError("COMMIT_UNCONFIRMED")
    return tuple(records)


def _dry_run_has_economic_linkage(connection: object, intent_id: str) -> bool:
    """A non-economic DRY_RUN row must not carry PAPER admission or consume evidence."""

    execute = getattr(connection, "execute", None)
    if not callable(execute):
        raise GrantError("COMMIT_UNCONFIRMED")
    try:
        rows = execute(text("SELECT canonical_result FROM idempotency_records")).scalars().all()
    except Exception:
        raise GrantError("COMMIT_UNCONFIRMED") from None
    for row in rows:
        if not isinstance(row, dict):
            raise GrantError("COMMIT_UNCONFIRMED")
        if str(row.get("intent_id") or "") == intent_id:
            return True
    return False


def _load_idempotency(connection: object, key: str) -> dict[str, Any] | None:
    execute = getattr(connection, "execute", None)
    if not callable(execute):
        return None
    row = execute(select(IdempotencyRow).where(IdempotencyRow.key == key)).one_or_none()
    if row is None:
        return None
    mapping = getattr(row, "_mapping", row)
    stored = mapping.get("canonical_result") if hasattr(mapping, "get") else None
    if not isinstance(stored, dict):
        raise GrantError("COMMIT_UNCONFIRMED")
    return stored


def unresolved_outcome(recovered: object) -> bool:
    """True when a recovered close cannot yet release campaign inventory."""

    outcome = str(getattr(recovered, "outcome", "NONE"))
    attempt = str(getattr(recovered, "attempt_state", "") or "")
    if outcome in _UNRESOLVED:
        return True
    return attempt in {"EXCLUSIVE", "SUBMISSION_NOTED"} and outcome not in _TERMINAL
