"""Typed Lane 2A consumer of certified Lane 4A v5 durability APIs.

The caller owns the engine. Each adapter call opens a transaction, invokes
the Lane 4A consumer, and commits. Freeze and discrepancy evidence is
committed even when a later exception is raised. This module does not
submit orders, open broker sockets, or treat a raw account identifier as
authentication. Production runtime wiring remains unauthorized.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from types import ModuleType
from typing import Any, TypeVar

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import SQLAlchemyError

from swingtrade.lane2a.accounting import PositionAccounting
from swingtrade.lane2a.contract import ApprovedTradeHandoff, envelope_digest
from swingtrade.lane2a.durability import ApprovalReceipt, DurableTradeRecord
from swingtrade.lane2a.errors import Lane2ARejected
from swingtrade.lane2a.lane4a_adapter import (
    LANE4A_AUTHORIZES_SUBMISSION,
    LANE4A_CONTRACT_VERSION,
    map_fill_event,
    require_exit_reservation_identity,
    require_native_oco_evidence,
    require_release_observation,
)
from swingtrade.lane2a.native_oco import (
    BrokerNativeOcoObservation,
    originate_native_oco_evidence,
    require_verified_broker_native_oco,
)

T = TypeVar("T")

_SAFETY_KINDS = frozenset(
    {
        "ENTRY_OVERFILL",
        "RESERVATION_OVERFILL",
        "EXIT_OVERFILL_OR_COVERAGE",
        "LATE_FILL_AFTER_TERMINAL",
        "CONFLICTING_TERMINAL_OBSERVATION",
    }
)


@dataclass(frozen=True)
class Lane4AConsumerBinding:
    campaign_id: str
    campaign_binding: str
    account_namespace: str
    account_binding: str
    environment: str
    host: str
    session_id: str
    daily_risk_id: str


class Lane4ADurabilityAdapter:
    """Isolated Lane 2A durability adapter. Not production runtime wiring."""

    production_adapter_wired = False
    synthetic_boundary = False

    def __init__(
        self,
        engine: Engine,
        *,
        binding: Lane4AConsumerBinding,
        lease_owner: str,
        now: Callable[[], datetime],
    ) -> None:
        self._engine = engine
        self._binding = binding
        self._lease_owner = lease_owner
        self._now = now
        self._consumer = _load_certified_consumer()
        self._handoffs: dict[str, ApprovedTradeHandoff] = {}
        self._handoff_ids: dict[str, str] = {}
        self._claims: dict[str, Any] = {}
        self._exit_intents: dict[str, dict[str, str]] = {}
        self._oco_observations: dict[str, BrokerNativeOcoObservation] = {}

    @property
    def account_binding(self) -> str:
        return self._binding.account_binding

    def require_authenticated_approval(self, handoff: ApprovedTradeHandoff) -> ApprovalReceipt:
        snapshot = self._transact(
            lambda connection: self._consumer.require_authenticated_approval(
                connection, handoff.approval_request_id
            )
        )
        if snapshot.approval_receipt_id is None or not snapshot.attended_confirmed:
            raise Lane2ARejected("DURABLE_APPROVAL_REQUIRED")
        if snapshot.revoked:
            raise Lane2ARejected("APPROVAL_REVOKED")
        return ApprovalReceipt(
            approval_identity=handoff.approval_identity,
            approval_request_id=snapshot.approval_request_id,
            approval_receipt_digest=handoff.approval_receipt_digest,
            source_instruction_id=snapshot.source_instruction_id,
            completion_revision=snapshot.completion_revision,
            envelope_digest=envelope_digest(handoff),
            upstream_digest=handoff.upstream_digest(),
            campaign_id=snapshot.campaign_id,
            account_id=handoff.account_id,
            authenticated=True,
            attended_confirmation=snapshot.attended_confirmed,
            durable_approval=True,
            revoked=snapshot.revoked,
        )

    def require_admitted_handoff(self, handoff: ApprovedTradeHandoff) -> DurableTradeRecord:
        self.require_authenticated_approval(handoff)
        grant = self._grant()

        def _admit(connection: Connection) -> Any:
            return self._consumer.require_admitted_handoff(
                connection,
                handoff.approval_request_id,
                grant=grant,
                recorded_at=self._now(),
                event_id=_admission_event_id(handoff.source_instruction_id),
            )

        try:
            view = self._transact(_admit)
        except Exception as error:
            code = getattr(error, "code", None)
            if isinstance(code, str) and code != "":
                raise Lane2ARejected(code) from error
            raise
        if view.account_binding != self._binding.account_binding:
            raise Lane2ARejected("ACCOUNT_BINDING_MISMATCH")
        if view.authorizes_submission or LANE4A_AUTHORIZES_SUBMISSION:
            raise Lane2ARejected("SUBMISSION_NOT_AUTHORIZED")
        self._handoffs[handoff.source_instruction_id] = handoff
        self._handoff_ids[handoff.source_instruction_id] = view.admission.handoff_id
        return self.restart_view(handoff.source_instruction_id)

    def require_admitted(self, handoff: ApprovedTradeHandoff) -> DurableTradeRecord:
        return self.require_admitted_handoff(handoff)

    def claim_outbox(
        self, handoff: ApprovedTradeHandoff, *, lease_owner: str
    ) -> DurableTradeRecord:
        handoff_id = self._require_handoff_id(handoff.source_instruction_id)
        now = self._now()

        def _claim(connection: Connection) -> Any:
            view = self._consumer.reconcile_handoff_view(connection, handoff_id)
            broker_state = str(view.get("broker_state", ""))
            if broker_state in {"SUBMISSION_NOTED", "UNKNOWN", "ACKNOWLEDGED", "FILLED"}:
                return self._consumer.claim_reconciliation_attempt(
                    connection, handoff_id, lease_owner=lease_owner, now=now
                )
            return self._consumer.claim_exclusive_attempt(
                connection, handoff_id, lease_owner=lease_owner, now=now
            )

        claim = self._transact(_claim)
        self._claims[handoff.source_instruction_id] = claim
        self._lease_owner = lease_owner
        return self.restart_view(handoff.source_instruction_id)

    def persist_pre_dispatch(
        self, instruction_id: str, *, client_order_id: str
    ) -> DurableTradeRecord:
        claim = self._require_claim(instruction_id)
        if client_order_id != claim.client_order_id:
            raise Lane2ARejected("CLIENT_ORDER_IDENTITY_MISMATCH")
        noted = self._transact(
            lambda connection: self._consumer.persist_pre_dispatch(
                connection,
                claim.handoff_id,
                lease_owner=claim.lease_owner,
                claim_generation=claim.claim_generation,
                now=self._now(),
            )
        )
        self._claims[instruction_id] = noted
        return self.restart_view(instruction_id)

    def persist_ack(self, instruction_id: str, payload: dict[str, object]) -> None:
        del payload
        self.restart_view(instruction_id)

    def persist_state(self, instruction_id: str, **kwargs: object) -> DurableTradeRecord:
        entry_state = str(kwargs.get("entry_state") or "")
        if entry_state == "UNKNOWN":
            self.persist_unknown(instruction_id)
        fill_id = kwargs.get("fill_event_id")
        filled_qty = kwargs.get("cumulative_qty", kwargs.get("filled_qty"))
        broker_order_id = str(kwargs.get("broker_order_id") or kwargs.get("broker_entry_id") or "")
        client_order_id = str(kwargs.get("client_order_id") or "")
        if client_order_id == "":
            client_order_id = self.restart_view(instruction_id).client_order_id or ""
        qty = Decimal(str(filled_qty)) if filled_qty is not None else Decimal("0")
        if isinstance(fill_id, str) and fill_id != "" and qty > 0:
            if broker_order_id == "":
                raise Lane2ARejected("FILL_EVENT_IDENTITY_REQUIRED")
            self.persist_fill(
                instruction_id,
                fill_event_id=fill_id,
                broker_order_id=broker_order_id,
                client_order_id=client_order_id,
                role=str(kwargs.get("role") or "ENTRY"),
                cumulative_qty=qty,
                reservation_id=(
                    str(kwargs["reservation_id"])
                    if kwargs.get("reservation_id") is not None
                    else None
                ),
                bound_client_order_id=(
                    str(kwargs["bound_client_order_id"])
                    if kwargs.get("bound_client_order_id") is not None
                    else None
                ),
                bound_broker_order_id=(
                    str(kwargs["bound_broker_order_id"])
                    if kwargs.get("bound_broker_order_id") is not None
                    else None
                ),
            )
        return self.restart_view(instruction_id)

    def record_exit_intent(self, instruction_id: str, intent_id: str, state: str) -> None:
        intents = self._exit_intents.setdefault(instruction_id, {})
        prior = intents.get(intent_id)
        if prior in {"FILLED", "CANCELED", "CLOSED"} and state != prior:
            raise Lane2ARejected("EXIT_INTENT_TERMINAL")
        if state == "UNKNOWN":
            self.hold_unknown_exit(instruction_id, reservation_id=intent_id)
        elif state in {"RESERVED", "STOP", "TARGET", "TIMED", "CONDITIONAL", "OCO"}:
            raise Lane2ARejected("EXIT_RESERVATION_FIELDS_REQUIRED")
        intents[intent_id] = state
        self.restart_view(instruction_id)

    def restart_view(self, instruction_id: str) -> DurableTradeRecord:
        handoff = self._handoffs.get(instruction_id)
        if handoff is None:
            raise Lane2ARejected("DURABLE_ADMISSION_REQUIRED")
        handoff_id = self._require_handoff_id(instruction_id)

        def _read(connection: Connection) -> tuple[dict[str, object], Any]:
            view = self._consumer.reconcile_handoff_view(connection, handoff_id)
            position = self._consumer.read_position_accounting(connection, handoff_id)
            return view, position

        view, position = self._transact(_read)
        accounting = PositionAccounting(
            requested_entry_qty=position.requested_entry_qty,
            cumulative_entry_fills=position.cumulative_entry_fills,
            cumulative_exit_fills=position.cumulative_exit_fills,
            outstanding_exit_reservations=position.outstanding_exit_reservations,
        )
        claim = self._claims.get(instruction_id)
        return DurableTradeRecord(
            handoff=handoff,
            admission_id=handoff_id,
            outbox_id=str(view.get("intent_id", handoff.outbox_delivery_id)),
            economics_digest=envelope_digest(handoff),
            upstream_digest=handoff.upstream_digest(),
            campaign_id=position.campaign_id,
            account_id=handoff.account_id,
            lease_owner=None if claim is None else claim.lease_owner,
            claim_generation=0 if claim is None else claim.claim_generation,
            pre_dispatch_committed=str(view.get("broker_state", ""))
            not in {"", "ADMITTED", "PREPARED", "CLAIMED"},
            entry_state=str(view.get("broker_state", "PREPARED")),
            filled_qty=position.cumulative_entry_fills,
            remaining_qty=position.unfilled_entry_qty,
            client_order_id=str(view.get("client_order_id") or "") or None,
            last_outcome=str(view.get("broker_state", "NONE")),
            accounting=accounting,
            blocked_reason="EXECUTION_FROZEN" if position.execution_frozen else None,
            exit_intents=dict(self._exit_intents.get(instruction_id, {})),
            broker_entry_id=str(view.get("broker_order_id") or "") or None,
        )

    def persist_unknown(self, instruction_id: str) -> DurableTradeRecord:
        claim = self._require_claim(instruction_id)
        noted = self._transact(
            lambda connection: self._consumer.persist_unknown(
                connection,
                claim.handoff_id,
                lease_owner=claim.lease_owner,
                claim_generation=claim.claim_generation,
                now=self._now(),
            )
        )
        self._claims[instruction_id] = noted
        return self.restart_view(instruction_id)

    def persist_fill(
        self,
        instruction_id: str,
        *,
        fill_event_id: str,
        broker_order_id: str,
        client_order_id: str,
        role: str,
        cumulative_qty: Decimal,
        reservation_id: str | None = None,
        bound_client_order_id: str | None = None,
        bound_broker_order_id: str | None = None,
    ) -> Any:
        mapped = map_fill_event(
            fill_event_id=fill_event_id,
            broker_order_id=broker_order_id,
            client_order_id=client_order_id,
            role=role,
            cumulative_qty=cumulative_qty,
            account_binding=self._binding.account_binding,
            reservation_id=reservation_id,
            bound_client_order_id=bound_client_order_id,
            bound_broker_order_id=bound_broker_order_id,
        )
        claim = self._require_claim(instruction_id)
        accounting = self._accounting_module()
        event = accounting.FillEvent(
            broker_fill_id=mapped.broker_fill_id,
            broker_order_id=mapped.broker_order_id,
            client_order_id=mapped.client_order_id,
            role=mapped.role,
            cumulative_qty=mapped.cumulative_qty,
            observed_at=self._now(),
            account_binding=mapped.account_binding,
            reservation_id=mapped.reservation_id,
        )
        return self._transact(
            lambda connection: self._consumer.persist_fill_event(
                connection,
                claim.handoff_id,
                event,
                lease_owner=claim.lease_owner,
                claim_generation=claim.claim_generation,
                now=self._now(),
            )
        )

    def reserve_exit(
        self,
        instruction_id: str,
        *,
        reservation_id: str,
        exit_kind: str,
        quantity: Decimal,
        client_order_id: str,
        coverage_group: str | None = None,
    ) -> Any:
        require_exit_reservation_identity(client_order_id=client_order_id)
        claim = self._require_claim(instruction_id)
        return self._transact(
            lambda connection: self._consumer.reserve_exit_quantity(
                connection,
                claim.handoff_id,
                reservation_id=reservation_id,
                exit_kind=exit_kind,
                quantity=quantity,
                coverage_group=coverage_group,
                account_binding=self._binding.account_binding,
                client_order_id=client_order_id,
                lease_owner=claim.lease_owner,
                claim_generation=claim.claim_generation,
                recorded_at=self._now(),
                now=self._now(),
            )
        )

    def bind_exit_order(
        self,
        instruction_id: str,
        *,
        reservation_id: str,
        broker_order_id: str,
        client_order_id: str,
    ) -> Any:
        require_exit_reservation_identity(client_order_id=client_order_id)
        if broker_order_id == "":
            raise Lane2ARejected("EXIT_ORDER_IDENTITY_REQUIRED")
        claim = self._require_claim(instruction_id)
        return self._transact(
            lambda connection: self._consumer.bind_exit_order(
                connection,
                reservation_id,
                broker_order_id=broker_order_id,
                client_order_id=client_order_id,
                account_binding=self._binding.account_binding,
                lease_owner=claim.lease_owner,
                claim_generation=claim.claim_generation,
                now=self._now(),
            )
        )

    def persist_exit_observation(
        self,
        instruction_id: str,
        *,
        observation_id: str,
        reservation_id: str,
        broker_order_id: str,
        client_order_id: str,
        kind: str,
    ) -> Any:
        claim = self._require_claim(instruction_id)
        accounting = self._accounting_module()
        observation = accounting.ExitObservation(
            observation_id=observation_id,
            reservation_id=reservation_id,
            broker_order_id=broker_order_id,
            client_order_id=client_order_id,
            kind=kind,
            observed_at=self._now(),
            account_binding=self._binding.account_binding,
        )
        return self._transact(
            lambda connection: self._consumer.persist_exit_observation(
                connection,
                observation,
                lease_owner=claim.lease_owner,
                claim_generation=claim.claim_generation,
                now=self._now(),
            )
        )

    def persist_native_oco_evidence(
        self,
        instruction_id: str,
        *,
        evidence_id: str,
        coverage_group: str,
        reservation_id_a: str,
        reservation_id_b: str,
        client_order_id_a: str,
        client_order_id_b: str,
        broker_order_id_a: str,
        broker_order_id_b: str,
        observation: BrokerNativeOcoObservation | None = None,
    ) -> Any:
        require_native_oco_evidence(
            client_order_id_a=client_order_id_a,
            client_order_id_b=client_order_id_b,
            broker_order_id_a=broker_order_id_a,
            broker_order_id_b=broker_order_id_b,
        )
        if evidence_id == "" or coverage_group == "":
            raise Lane2ARejected("NATIVE_OCO_EVIDENCE_REQUIRED")
        verified = require_verified_broker_native_oco(
            observation,
            account_binding=self._binding.account_binding,
            coverage_group=coverage_group,
            reservation_id_a=reservation_id_a,
            reservation_id_b=reservation_id_b,
            client_order_id_a=client_order_id_a,
            client_order_id_b=client_order_id_b,
            broker_order_id_a=broker_order_id_a,
            broker_order_id_b=broker_order_id_b,
        )
        claim = self._require_claim(instruction_id)
        self._require_matching_reservations(
            claim.handoff_id,
            coverage_group=coverage_group,
            reservation_id_a=reservation_id_a,
            reservation_id_b=reservation_id_b,
            client_order_id_a=client_order_id_a,
            client_order_id_b=client_order_id_b,
            broker_order_id_a=broker_order_id_a,
            broker_order_id_b=broker_order_id_b,
        )
        accounting = self._accounting_module()
        evidence = accounting.NativeOcoEvidence(
            evidence_id=evidence_id,
            handoff_id=claim.handoff_id,
            coverage_group=coverage_group,
            account_binding=self._binding.account_binding,
            reservation_id_a=reservation_id_a,
            reservation_id_b=reservation_id_b,
            client_order_id_a=client_order_id_a,
            client_order_id_b=client_order_id_b,
            broker_order_id_a=broker_order_id_a,
            broker_order_id_b=broker_order_id_b,
            observed_at=self._now(),
        )
        stored = self._transact(
            lambda connection: self._consumer.persist_native_oco_evidence(
                connection,
                evidence,
                lease_owner=claim.lease_owner,
                claim_generation=claim.claim_generation,
                now=self._now(),
            )
        )
        self._oco_observations[instruction_id] = verified
        return stored

    def originate_native_oco_evidence(self, instruction_id: str) -> Any:
        del instruction_id
        return originate_native_oco_evidence()

    def start_cancel_replace(
        self,
        instruction_id: str,
        *,
        reservation_id: str,
        replacement_reservation_id: str,
        replacement_client_order_id: str,
    ) -> Any:
        require_exit_reservation_identity(client_order_id=replacement_client_order_id)
        claim = self._require_claim(instruction_id)
        return self._transact(
            lambda connection: self._consumer.start_cancel_replace(
                connection,
                reservation_id,
                replacement_reservation_id=replacement_reservation_id,
                replacement_client_order_id=replacement_client_order_id,
                account_binding=self._binding.account_binding,
                lease_owner=claim.lease_owner,
                claim_generation=claim.claim_generation,
                recorded_at=self._now(),
                now=self._now(),
            )
        )

    def arbitrate_competing_exit(
        self,
        instruction_id: str,
        *,
        trigger_kind: str,
        reservation_id: str,
        exit_kind: str,
        quantity: Decimal,
        client_order_id: str,
        coverage_group: str | None = None,
    ) -> Any:
        require_exit_reservation_identity(client_order_id=client_order_id)
        claim = self._require_claim(instruction_id)
        return self._transact(
            lambda connection: self._consumer.arbitrate_competing_exit(
                connection,
                claim.handoff_id,
                trigger_kind=trigger_kind,
                reservation_id=reservation_id,
                exit_kind=exit_kind,
                quantity=quantity,
                coverage_group=coverage_group,
                account_binding=self._binding.account_binding,
                client_order_id=client_order_id,
                lease_owner=claim.lease_owner,
                claim_generation=claim.claim_generation,
                recorded_at=self._now(),
                now=self._now(),
            )
        )

    def persist_coverage_evidence(
        self,
        instruction_id: str,
        *,
        coverage_group: str,
        reservation_ids: tuple[str, ...],
    ) -> None:
        claim = self._require_claim(instruction_id)
        self._transact(
            lambda connection: self._consumer.persist_coverage_evidence(
                connection,
                claim.handoff_id,
                coverage_group=coverage_group,
                reservation_ids=reservation_ids,
                account_binding=self._binding.account_binding,
                lease_owner=claim.lease_owner,
                claim_generation=claim.claim_generation,
                now=self._now(),
            )
        )

    def hold_unknown_exit(self, instruction_id: str, *, reservation_id: str) -> Any:
        claim = self._require_claim(instruction_id)
        return self._transact(
            lambda connection: self._consumer.hold_unknown_exit(
                connection,
                reservation_id,
                account_binding=self._binding.account_binding,
                lease_owner=claim.lease_owner,
                claim_generation=claim.claim_generation,
                now=self._now(),
            )
        )

    def release_exit(
        self,
        instruction_id: str,
        *,
        reservation_id: str,
        reason: str,
        observation_id: str | None,
    ) -> Any:
        require_release_observation(observation_id)
        claim = self._require_claim(instruction_id)
        return self._transact(
            lambda connection: self._consumer.release_exit(
                connection,
                reservation_id,
                account_binding=self._binding.account_binding,
                lease_owner=claim.lease_owner,
                claim_generation=claim.claim_generation,
                reason=reason,
                now=self._now(),
                observation_id=observation_id,
            )
        )

    def read_position(self, instruction_id: str) -> Any:
        handoff_id = self._require_handoff_id(instruction_id)
        return self._transact(
            lambda connection: self._consumer.read_position_accounting(connection, handoff_id)
        )

    def reconstruct_after_restart(self, instruction_id: str) -> dict[str, object]:
        """Rebuild durable state from a new connection after commit."""

        record = self.restart_view(instruction_id)
        position = self.read_position(instruction_id)
        return {
            "instruction_id": instruction_id,
            "handoff_id": record.admission_id,
            "client_order_id": record.client_order_id,
            "entry_state": record.entry_state,
            "execution_frozen": position.execution_frozen,
            "open_position": position.open_position,
            "unfilled_entry_qty": position.unfilled_entry_qty,
            "may_resubmit": False,
            "authorizes_submission": False,
            "genuine_broker_native_oco": False,
            "synthetic_oco_observation": instruction_id in self._oco_observations,
        }

    def _grant(self) -> Any:
        admission = importlib.import_module("swingtrade.lane4a.admission")
        return admission.OperationalGrant(
            campaign_id=self._binding.campaign_id,
            campaign_binding=self._binding.campaign_binding,
            account_namespace=self._binding.account_namespace,
            account_binding=self._binding.account_binding,
            environment=self._binding.environment,
            host=self._binding.host,
            session_id=self._binding.session_id,
            daily_risk_id=self._binding.daily_risk_id,
        )

    def _accounting_module(self) -> ModuleType:
        return importlib.import_module("swingtrade.lane4a.accounting")

    def _require_handoff_id(self, instruction_id: str) -> str:
        handoff_id = self._handoff_ids.get(instruction_id)
        if handoff_id is None:
            raise Lane2ARejected("DURABLE_ADMISSION_REQUIRED")
        return handoff_id

    def _require_claim(self, instruction_id: str) -> Any:
        claim = self._claims.get(instruction_id)
        if claim is None:
            raise Lane2ARejected("CLAIM_REQUIRED")
        return claim

    def _require_matching_reservations(
        self,
        handoff_id: str,
        *,
        coverage_group: str,
        reservation_id_a: str,
        reservation_id_b: str,
        client_order_id_a: str,
        client_order_id_b: str,
        broker_order_id_a: str,
        broker_order_id_b: str,
    ) -> None:
        expected = {
            reservation_id_a: (client_order_id_a, broker_order_id_a),
            reservation_id_b: (client_order_id_b, broker_order_id_b),
        }

        def _read(connection: Connection) -> list[Any]:
            return list(
                connection.execute(
                    text(
                        "SELECT reservation_id, client_order_id, broker_order_id, "
                        "coverage_group, account_binding FROM lane4a_exit_reservations "
                        "WHERE handoff_id = :id"
                    ),
                    {"id": handoff_id},
                ).mappings()
            )

        rows = self._transact(_read)
        present = {
            str(row["reservation_id"]): row
            for row in rows
            if str(row["reservation_id"]) in expected
        }
        if not present:
            return
        if set(present) != set(expected):
            raise Lane2ARejected("NATIVE_OCO_EVIDENCE_REQUIRED")
        for reservation_id, (client_id, broker_id) in expected.items():
            row = present[reservation_id]
            if str(row.get("account_binding") or "") != self._binding.account_binding:
                raise Lane2ARejected("ACCOUNT_BINDING_MISMATCH")
            if str(row.get("client_order_id") or "") != client_id:
                raise Lane2ARejected("NATIVE_OCO_EVIDENCE_REQUIRED")
            bound = str(row.get("broker_order_id") or "")
            if bound not in {"", broker_id}:
                raise Lane2ARejected("BROKER_IDENTITY_CONFLICT")
            group = str(row.get("coverage_group") or "")
            if group not in {"", coverage_group}:
                raise Lane2ARejected("NATIVE_OCO_EVIDENCE_REQUIRED")

    def _transact(self, operation: Callable[[Connection], T]) -> T:
        connection = self._engine.connect()
        transaction = connection.begin()
        try:
            result = operation(connection)
            transaction.commit()
            return result
        except Exception:
            if _safety_evidence_present(connection):
                transaction.commit()
            else:
                transaction.rollback()
            raise
        finally:
            connection.close()


def _extend_combined_lane4a_path() -> None:
    """Allow isolated combined tests to load certified Lane 4A beside Lane 2A."""

    import os
    import sys
    from pathlib import Path

    root = os.environ.get("LANE4A_SOURCE_ROOT", "")
    if root == "":
        return
    src = Path(root) / "src"
    package = src / "swingtrade" / "lane4a"
    if not package.is_dir():
        raise Lane2ARejected("LANE4A_RUNTIME_UNAVAILABLE")
    if str(src) not in sys.path:
        sys.path.append(str(src))
    import swingtrade

    lane4a_swingtrade = str(src / "swingtrade")
    if lane4a_swingtrade not in [str(item) for item in swingtrade.__path__]:
        swingtrade.__path__.append(lane4a_swingtrade)


def _admission_event_id(instruction_id: str) -> str:
    """PAPER writer event identities are lowercase tokens without hyphens."""

    cleaned = "".join(
        char if char.isalnum() or char == "_" else "_" for char in instruction_id.lower()
    )
    token = f"lane2a_admit_{cleaned}"
    if len(token) < 8:
        token = f"{token}_event"
    return token[:64]


def _load_certified_consumer() -> ModuleType:
    _extend_combined_lane4a_path()
    try:
        consumer = importlib.import_module("swingtrade.lane4a.consumer")
        types = importlib.import_module("swingtrade.lane4a.types")
    except ImportError as error:
        raise Lane2ARejected("LANE4A_RUNTIME_UNAVAILABLE") from error
    contract = consumer.consumer_contract()
    if contract.contract_version != LANE4A_CONTRACT_VERSION:
        raise Lane2ARejected("LANE4A_CONTRACT_MISMATCH")
    if types.CONTRACT_VERSION != LANE4A_CONTRACT_VERSION:
        raise Lane2ARejected("LANE4A_CONTRACT_MISMATCH")
    if contract.authorizes_submission:
        raise Lane2ARejected("SUBMISSION_NOT_AUTHORIZED")
    return consumer


def _safety_evidence_present(connection: Connection) -> bool:
    try:
        frozen = connection.execute(
            text(
                "SELECT EXISTS ("
                "SELECT 1 FROM lane4a_execution_handoffs WHERE execution_frozen IS TRUE"
                ")"
            )
        ).scalar()
        kinds = connection.execute(
            text("SELECT kind FROM lane4a_accounting_discrepancies")
        ).scalars()
        return bool(frozen) or any(str(kind) in _SAFETY_KINDS for kind in kinds)
    except SQLAlchemyError:
        return False
