"""Typed Lane 2A consumer of published Lane 4A v6 durability APIs.

The caller owns the engine. Each adapter call opens a transaction, invokes
the Lane 4A consumer, and commits. Freeze and discrepancy evidence is
committed only when this operation wrote new safety evidence for the same
handoff. This module does not submit orders, open broker sockets, or treat
a raw account identifier as authentication. Production runtime wiring
remains unauthorized.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from types import ModuleType
from typing import Any, TypeVar

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import SQLAlchemyError

from swingtrade.lane2a.accounting import PositionAccounting
from swingtrade.lane2a.close_capacity import (
    CLOSE_CAPACITY_CONTRACT,
    authenticated_parent_observation,
    close_capacity_module,
    close_reservation_id,
    durable_oco_coverage,
    later_observation_time,
    paper_intent_from_parent,
    persist_producer_receipts,
    policy_accepted,
    record_protective_reservation,
    recover_parent_close_capacity,
    release_protective_reservation,
    require_parent_close_capacity_reconciled,
    stored_release_document,
    stored_terminal_observation_id,
)
from swingtrade.lane2a.contract import (
    ApprovedTradeHandoff,
    ProfitTarget,
    TimeRule,
    envelope_digest,
    lane3a_economics_digest,
)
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
from swingtrade.persistence import canonical_decimal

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
_ACK_STATUSES = frozenset({"new", "accepted", "pending_new", "partially_filled", "filled"})
_REJECT_STATUSES = frozenset({"rejected", "canceled", "cancelled"})
_UNSUPPORTED_EXIT_INTENTS = frozenset(
    {
        "RESERVED",
        "STOP",
        "TARGET",
        "TIMED",
        "CONDITIONAL",
        "OCO",
        "FILLED",
        "CANCELED",
        "CLOSED",
        "SUBMITTED",
        "DEFERRED",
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


@dataclass(frozen=True)
class _RecoveredClaim:
    handoff_id: str
    intent_id: str
    client_order_id: str
    lease_owner: str
    claim_generation: int
    broker_state: str
    consumed: bool
    admission_digest: str
    approval_request_id: str
    authorizes_submission: bool = False


@dataclass(frozen=True)
class _SafetySnapshot:
    frozen: bool
    discrepancy_ids: frozenset[str]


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
        self._store = importlib.import_module("swingtrade.lane4a.store")
        self._handoffs: dict[str, ApprovedTradeHandoff] = {}
        self._handoff_ids: dict[str, str] = {}
        self._claims: dict[str, Any] = {}
        self._exit_intents: dict[str, dict[str, str]] = {}
        self._oco_observations: dict[str, BrokerNativeOcoObservation] = {}
        self._blocked_reasons: dict[str, str] = {}
        self._last_observation_time: datetime | None = None

    def _observation_time(self) -> datetime:
        """Stamp broker receipts so later child status cannot share a timestamp."""

        current = self._now()
        last = self._last_observation_time
        if last is not None and current <= last:
            current = last + timedelta(seconds=1)
        self._last_observation_time = current
        return current

    @property
    def account_binding(self) -> str:
        return self._binding.account_binding

    def require_authenticated_approval(self, handoff: ApprovedTradeHandoff) -> ApprovalReceipt:
        def _load(connection: Connection) -> tuple[Any, dict[str, Any], dict[str, str] | None]:
            snapshot = self._consumer.require_authenticated_approval(
                connection, handoff.approval_request_id
            )
            economics = self._store.load_economics(
                connection, handoff.approval_request_id, snapshot.completion_revision
            )
            if economics is None or economics.get("superseded"):
                raise Lane2ARejected("ECONOMICS_ABSENT")
            admitted = self._existing_admission_identity(
                connection, handoff.approval_request_id
            )
            return snapshot, economics, admitted

        try:
            snapshot, economics, admitted = self._transact(_load)
        except Lane2ARejected:
            raise
        except Exception as error:
            code = getattr(error, "code", None)
            if isinstance(code, str) and code != "":
                raise Lane2ARejected(code) from error
            raise
        if snapshot.approval_receipt_id is None or not snapshot.attended_confirmed:
            raise Lane2ARejected("DURABLE_APPROVAL_REQUIRED")
        if snapshot.revoked:
            raise Lane2ARejected("APPROVAL_REVOKED")
        stored = economics["canonical_economics"]
        stored_digest = str(economics["economics_digest"])
        _require_caller_matches_stored_approval(handoff, snapshot, stored, stored_digest)
        if admitted is not None:
            _require_caller_matches_admission(handoff, admitted, self._binding)
        return ApprovalReceipt(
            approval_identity=str(stored["approval_identity"]),
            approval_request_id=snapshot.approval_request_id,
            approval_receipt_digest=stored_digest,
            source_instruction_id=snapshot.source_instruction_id,
            completion_revision=snapshot.completion_revision,
            envelope_digest=envelope_digest(handoff),
            upstream_digest=lane3a_economics_digest(handoff),
            campaign_id=snapshot.campaign_id,
            account_id=(
                admitted["account_namespace"]
                if admitted is not None
                else self._binding.account_namespace
            ),
            authenticated=True,
            attended_confirmation=snapshot.attended_confirmed,
            durable_approval=True,
            revoked=snapshot.revoked,
        )

    def require_admitted_handoff(self, handoff: ApprovedTradeHandoff) -> DurableTradeRecord:
        self.require_authenticated_approval(handoff)

        def _retrieve(connection: Connection) -> dict[str, str]:
            _lock_approval_request(connection, handoff.approval_request_id)
            try:
                admitted = self._consumer.require_existing_admission(
                    connection,
                    handoff.approval_request_id,
                    grant=self._operational_grant(),
                )
            except Exception as error:
                code = getattr(error, "code", None)
                if code == "DURABLE_ADMISSION_REQUIRED":
                    raise Lane2ARejected("DURABLE_ADMISSION_REQUIRED") from error
                raise
            existing = {
                "handoff_id": str(admitted.admission.handoff_id),
                "intent_id": str(admitted.admission.intent_id),
                "client_order_id": str(admitted.admission.client_order_id),
                "account_namespace": self._binding.account_namespace,
                "account_binding": str(admitted.account_binding),
                "campaign_id": str(admitted.campaign_id),
                "campaign_binding": self._binding.campaign_binding,
            }
            _lock_handoff_row(connection, existing["handoff_id"])
            _require_caller_matches_admission(handoff, existing, self._binding)
            stored_account = self._store.load_handoff_account(connection, existing["handoff_id"])
            if stored_account["account_binding"] != self._binding.account_binding:
                raise Lane2ARejected("ACCOUNT_BINDING_MISMATCH")
            if stored_account["campaign_id"] != self._binding.campaign_id:
                raise Lane2ARejected("CAMPAIGN_BINDING_MISMATCH")
            view = self._consumer.reconcile_handoff_view(connection, existing["handoff_id"])
            if (
                view.get("authorizes_submission")
                or admitted.authorizes_submission
                or LANE4A_AUTHORIZES_SUBMISSION
            ):
                raise Lane2ARejected("SUBMISSION_NOT_AUTHORIZED")
            return existing

        try:
            stored = self._transact(_retrieve)
        except Lane2ARejected:
            raise
        except Exception as error:
            code = getattr(error, "code", None)
            if isinstance(code, str) and code != "":
                raise Lane2ARejected(code) from error
            raise
        self._handoffs[handoff.source_instruction_id] = handoff
        self._handoff_ids[handoff.source_instruction_id] = stored["handoff_id"]
        return self.restart_view(handoff.source_instruction_id)

    def require_admitted(self, handoff: ApprovedTradeHandoff) -> DurableTradeRecord:
        return self.require_admitted_handoff(handoff)

    def recover_durable(self, instruction_id: str) -> DurableTradeRecord:
        """Rebuild caches from authenticated durable rows. Does not resubmit."""

        def _load(connection: Connection) -> dict[str, Any]:
            row = _lookup_instruction(connection, instruction_id)
            if row is None or row.get("handoff_id") in {None, ""}:
                raise Lane2ARejected("DURABLE_ADMISSION_REQUIRED")
            economics = self._store.load_economics(
                connection,
                str(row["approval_request_id"]),
                int(row["completion_revision"]),
            )
            if economics is None or economics.get("superseded"):
                raise Lane2ARejected("ECONOMICS_ABSENT")
            stored_account = self._store.load_handoff_account(connection, str(row["handoff_id"]))
            admitted = self._consumer.require_existing_admission(
                connection,
                str(row["approval_request_id"]),
                grant=self._operational_grant(),
            )
            recovered = dict(
                self._consumer.reconcile_handoff_view(connection, str(row["handoff_id"]))
            )
            protected = self._fresh_process_view(connection, str(row["handoff_id"]))
            recovered["account_binding"] = admitted.account_binding
            recovered["campaign_id"] = admitted.campaign_id
            return {
                "row": row,
                "economics": economics,
                "account": stored_account,
                "recovered": recovered,
                "protected": protected,
            }

        try:
            loaded = self._transact(_load)
        except Lane2ARejected:
            raise
        except Exception as error:
            code = getattr(error, "code", None)
            if isinstance(code, str) and code != "":
                raise Lane2ARejected(code) from error
            raise
        row = loaded["row"]
        if loaded["account"]["account_binding"] != self._binding.account_binding:
            raise Lane2ARejected("ACCOUNT_BINDING_MISMATCH")
        if loaded["account"]["campaign_id"] != self._binding.campaign_id:
            raise Lane2ARejected("CAMPAIGN_BINDING_MISMATCH")
        handoff = _reconstruct_handoff(
            row, loaded["economics"], loaded["account"], loaded["recovered"]
        )
        self._handoffs[instruction_id] = handoff
        self._handoff_ids[instruction_id] = str(row["handoff_id"])
        recovered_claim = _claim_from_row(row)
        restore_claim = (
            recovered_claim is not None and recovered_claim.lease_owner == self._lease_owner
        )
        protected = loaded.get("protected")
        if restore_claim and protected is not None:
            if protected.lease_restored or protected.require_fresh_reconciliation_claim:
                restore_claim = False
        if restore_claim and recovered_claim is not None:
            self._claims[instruction_id] = recovered_claim
        return self.restart_view(instruction_id)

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

        claim = self._transact(_claim, handoff_id=handoff_id)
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
            ),
            handoff_id=claim.handoff_id,
        )
        self._claims[instruction_id] = noted
        return self.restart_view(instruction_id)

    def persist_ack(self, instruction_id: str, payload: dict[str, object]) -> None:
        if instruction_id.endswith(":exit"):
            raise Lane2ARejected("EXIT_ACK_RESERVATION_REQUIRED")
        claim = self._require_claim(instruction_id)
        broker_order_id = str(payload.get("id") or payload.get("broker_order_id") or "")
        client_order_id = str(payload.get("client_order_id") or "")
        status = str(payload.get("status") or "").lower()
        filled_qty = Decimal(str(payload.get("filled_qty") or "0"))
        if broker_order_id == "" or client_order_id == "":
            raise Lane2ARejected("ACK_IDENTITY_REQUIRED")
        if client_order_id != claim.client_order_id:
            raise Lane2ARejected("CLIENT_ORDER_IDENTITY_MISMATCH")
        if filled_qty < 0:
            raise Lane2ARejected("FILL_QUANTITY_REJECTED")
        if status in {"unknown", ""}:
            self.persist_unknown(instruction_id)
            return
        current = self.restart_view(instruction_id)
        if status == "expired":
            if current.entry_state == "EXPIRED":
                return
            outcome = "EXPIRED"
            broker_status = "expired"
        elif status in {"canceled", "cancelled"}:
            if current.entry_state == "CANCELLED":
                return
            outcome = "CANCELLED"
            broker_status = "canceled"
        elif status in _REJECT_STATUSES:
            if current.entry_state in {"REJECTED", "CANCELLED"}:
                return
            outcome = "REJECTED"
            broker_status = "rejected"
        elif status in _ACK_STATUSES:
            if current.entry_state in {"ACKNOWLEDGED", "PARTIAL_FILL", "FILLED"}:
                if current.broker_entry_id not in {None, "", broker_order_id}:
                    raise Lane2ARejected("BROKER_IDENTITY_CONFLICT")
                return
            outcome = "ACKNOWLEDGED"
            broker_status = "accepted" if status in {"filled", "partially_filled"} else status
        else:
            raise Lane2ARejected("BROKER_OUTCOME_REJECTED")
        self._record_observation(
            instruction_id,
            event_id=_observation_event_id(instruction_id, outcome.lower()),
            broker_status=broker_status,
            broker_order_id=broker_order_id,
            fill_quantity="0",
            outcome=outcome,
        )
        if outcome == "ACKNOWLEDGED":
            self._persist_parent_identity(instruction_id, broker_order_id)

    def persist_state(self, instruction_id: str, **kwargs: object) -> DurableTradeRecord:
        entry_state = str(kwargs.get("entry_state") or "")
        blocked_reason = kwargs.get("blocked_reason")
        if isinstance(blocked_reason, str) and blocked_reason != "":
            self._blocked_reasons[instruction_id] = blocked_reason
        fill_id = kwargs.get("fill_event_id")
        filled_qty = kwargs.get("cumulative_qty", kwargs.get("filled_qty"))
        broker_order_id = str(kwargs.get("broker_order_id") or kwargs.get("broker_entry_id") or "")
        client_order_id = str(kwargs.get("client_order_id") or "")
        if client_order_id == "":
            client_order_id = self.restart_view(instruction_id).client_order_id or ""
        qty = Decimal(str(filled_qty)) if filled_qty is not None else Decimal("0")
        handled = False
        if entry_state == "UNKNOWN":
            self.persist_unknown(instruction_id)
            handled = True
        if blocked_reason == "CANCEL_UNCERTAIN_FREEZE":
            self.persist_protection_event(
                instruction_id,
                kind="CANCEL_UNCERTAIN",
                payload={"reason": "CANCEL_UNCERTAIN_FREEZE"},
            )
            self.persist_protection_event(
                instruction_id,
                kind="FROZEN",
                payload={"reason": "CANCEL_UNCERTAIN_FREEZE"},
            )
            for reservation_id in (
                f"{instruction_id}:stop",
                f"{instruction_id}:target",
            ):
                try:
                    self.hold_unknown_exit(instruction_id, reservation_id=reservation_id)
                except Exception as error:
                    code = getattr(error, "reason", None) or getattr(error, "code", None)
                    if code not in {
                        "EXIT_RESERVATION_ABSENT",
                        "EXIT_INTENT_TERMINAL",
                        "RESERVATION_ABSENT",
                    }:
                        raise
            handled = True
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
                fill_price=_optional_price(kwargs.get("fill_price")),
            )
            handled = True
        elif (
            entry_state in {"FILLED", "PARTIALLY_FILLED"}
            and qty > 0
            and kwargs.get("role") in {"ENTRY", "EXIT"}
        ):
            raise Lane2ARejected("FILL_EVENT_IDENTITY_REQUIRED")
        if entry_state in {"ACKNOWLEDGED", "SUBMITTED"}:
            current = self.restart_view(instruction_id)
            if not current.pre_dispatch_committed:
                raise Lane2ARejected("SUBMISSION_MARKER_REQUIRED")
            if entry_state == "ACKNOWLEDGED":
                if broker_order_id == "":
                    raise Lane2ARejected("ACK_IDENTITY_REQUIRED")
                self.persist_ack(
                    instruction_id,
                    {
                        "id": broker_order_id,
                        "client_order_id": client_order_id,
                        "status": "accepted",
                        "filled_qty": "0",
                    },
                )
            handled = True
        elif entry_state in {"REJECTED", "CANCELED", "CANCELLED"}:
            current = self.restart_view(instruction_id)
            if current.entry_state == "CANCELLED":
                handled = True
            else:
                if broker_order_id == "":
                    broker_order_id = current.broker_entry_id or current.client_order_id or ""
                if broker_order_id == "":
                    raise Lane2ARejected("ACK_IDENTITY_REQUIRED")
                self.persist_ack(
                    instruction_id,
                    {
                        "id": broker_order_id,
                        "client_order_id": client_order_id,
                        "status": "rejected" if entry_state == "REJECTED" else "canceled",
                        "filled_qty": "0",
                    },
                )
                handled = True
        elif entry_state == "EXPIRED":
            current = self.restart_view(instruction_id)
            if current.entry_state != "EXPIRED":
                if broker_order_id == "":
                    broker_order_id = current.broker_entry_id or current.client_order_id or ""
                if broker_order_id == "":
                    raise Lane2ARejected("ACK_IDENTITY_REQUIRED")
                self.persist_ack(
                    instruction_id,
                    {
                        "id": broker_order_id,
                        "client_order_id": client_order_id,
                        "status": "expired",
                        "filled_qty": "0",
                    },
                )
            handled = True
        elif entry_state in {"PREPARED", "CLAIMED", "ADMITTED"}:
            handled = True
        elif entry_state not in {"", "UNKNOWN", "FILLED", "PARTIALLY_FILLED"} and not handled:
            raise Lane2ARejected("UNSUPPORTED_STATE_TRANSITION")
        protection_state = kwargs.get("protection_state")
        if isinstance(protection_state, str) and protection_state != "":
            self._persist_protection_observation(instruction_id, protection_state, kwargs)
        return self.restart_view(instruction_id)

    def record_exit_intent(self, instruction_id: str, intent_id: str, state: str) -> None:
        intents = self._exit_intents.setdefault(instruction_id, {})
        prior = intents.get(intent_id)
        if prior in {"FILLED", "CANCELED", "CLOSED"} and state != prior:
            raise Lane2ARejected("EXIT_INTENT_TERMINAL")
        if state == "UNKNOWN":
            self.hold_unknown_exit(instruction_id, reservation_id=intent_id)
            intents[intent_id] = state
            self.restart_view(instruction_id)
            return
        if state in _UNSUPPORTED_EXIT_INTENTS:
            raise Lane2ARejected("EXIT_INTENT_NOT_DURABLE")
        raise Lane2ARejected("EXIT_INTENT_UNSUPPORTED")

    def restart_view(self, instruction_id: str) -> DurableTradeRecord:
        if instruction_id not in self._handoffs or instruction_id not in self._handoff_ids:
            self.recover_durable(instruction_id)
        handoff = self._handoffs[instruction_id]
        handoff_id = self._require_handoff_id(instruction_id)

        def _read(
            connection: Connection,
        ) -> tuple[dict[str, object], Any, dict[str, Decimal], Any]:
            view = self._consumer.reconcile_handoff_view(connection, handoff_id)
            position = self._consumer.read_position_accounting(connection, handoff_id)
            protected = self._fresh_process_view(connection, handoff_id)
            order_exit_fills: dict[str, Decimal] = {}
            if protected is not None:
                if protected.authorizes_submission or protected.may_resubmit:
                    raise Lane2ARejected("SUBMISSION_NOT_AUTHORIZED")
                for item in self._consumer.read_per_order_accounting(connection, handoff_id):
                    if str(item.role) == "EXIT":
                        order_exit_fills[str(item.broker_order_id)] = Decimal(
                            str(item.accepted_cumulative_qty)
                        )
            return view, position, order_exit_fills, protected

        view, position, order_exit_fills, protected = self._transact(
            _read, handoff_id=handoff_id
        )
        broker_order_id = str(view.get("broker_order_id") or "")
        if broker_order_id == "" and protected is not None:
            parent = getattr(protected, "parent_broker_order_id", None)
            if parent not in {None, ""}:
                broker_order_id = str(parent)
            if broker_order_id == "":
                for item in getattr(protected, "broker_orders", ()):
                    if str(getattr(item, "role", "")) == "ENTRY":
                        identity = str(getattr(item, "broker_order_id", "") or "")
                        if identity:
                            broker_order_id = identity
                            break
        accounting = PositionAccounting(
            requested_entry_qty=position.requested_entry_qty,
            cumulative_entry_fills=position.cumulative_entry_fills,
            cumulative_exit_fills=position.cumulative_exit_fills,
            outstanding_exit_reservations=position.outstanding_exit_reservations,
        )
        if order_exit_fills:
            accounting.restore_exit_orders(order_exit_fills)
        claim = self._claims.get(instruction_id)
        blocked = self._blocked_reasons.get(instruction_id)
        if position.execution_frozen:
            blocked = "EXECUTION_FROZEN"
        if protected is not None and str(protected.protection_state) in {
            "FROZEN",
            "CANCEL_UNCERTAIN",
            "UNKNOWN",
        }:
            blocked = blocked or "CANCEL_UNCERTAIN_FREEZE"
        protection_state = "UNPROTECTED"
        closed = False
        terminal = False
        parent_id = broker_order_id
        child_ids: dict[str, str] = {}
        if protected is not None:
            if protected.authorizes_submission or protected.operationally_executable:
                raise Lane2ARejected("SUBMISSION_NOT_AUTHORIZED")
            protection_state = {
                "ACTIVE": "PROTECTED",
                "BROKER_ACCEPTED": "PROTECTION_PENDING",
                "FLAT": "CLOSED",
                "INTENDED": "PROTECTION_PENDING",
            }.get(str(protected.protection_state), str(protected.protection_state))
            closed = bool(protected.position_flat_confirmed)
            terminal = closed
            if protected.parent_broker_order_id:
                parent_id = str(protected.parent_broker_order_id)
            role_map = {
                "STOP": "stop_loss",
                "TARGET": "take_profit",
                "TARGET_1": "take_profit",
                "stop_loss": "stop_loss",
                "take_profit": "take_profit",
            }
            for child in protected.children:
                role = role_map.get(str(child.get("role") or ""), "")
                identity = str(child.get("broker_order_id") or "")
                if role and identity:
                    child_ids[role] = identity
            for reservation in getattr(protected, "reservations", ()):
                kind = str(reservation.get("exit_kind") or "")
                identity = str(reservation.get("broker_order_id") or "")
                role = "stop_loss" if kind == "STOP" else "take_profit" if kind == "TARGET" else ""
                if role and identity:
                    child_ids[role] = identity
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
            protection_state=protection_state,
            filled_qty=position.cumulative_entry_fills,
            remaining_qty=position.unfilled_entry_qty,
            client_order_id=str(view.get("client_order_id") or "") or None,
            last_outcome=str(view.get("last_broker_outcome") or view.get("broker_state", "NONE")),
            accounting=accounting,
            blocked_reason=blocked,
            exit_intents=dict(self._exit_intents.get(instruction_id, {})),
            broker_entry_id=parent_id or None,
            known_parent_id=parent_id or None,
            known_child_ids=child_ids,
            closed=closed,
            terminal_closure_confirmed=terminal,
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
            ),
            handoff_id=claim.handoff_id,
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
        fill_price: Decimal | None = None,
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
            fill_price=fill_price,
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
            fill_price=mapped.fill_price,
        )
        result = self._transact(
            lambda connection: self._consumer.persist_fill_event(
                connection,
                claim.handoff_id,
                event,
                lease_owner=claim.lease_owner,
                claim_generation=claim.claim_generation,
                now=self._now(),
            ),
            handoff_id=claim.handoff_id,
        )
        if role == "ENTRY" and not bool(getattr(result, "frozen", False)):
            current = self.restart_view(instruction_id)
            if current.entry_state == "SUBMISSION_NOTED":
                self.persist_ack(
                    instruction_id,
                    {
                        "id": broker_order_id,
                        "client_order_id": client_order_id,
                        "status": "accepted",
                        "filled_qty": "0",
                    },
                )
            position = self.read_position(instruction_id)
            filled = position.cumulative_entry_fills
            requested = position.requested_entry_qty
            current = self.restart_view(instruction_id)
            if filled > 0 and current.entry_state in {
                "ACKNOWLEDGED",
                "UNKNOWN",
                "PARTIAL_FILL",
                "FILLED",
            }:
                self._record_observation(
                    instruction_id,
                    event_id=_observation_event_id(
                        instruction_id, f"fill_{canonical_decimal(filled).replace('.', '_')}"
                    ),
                    broker_status="filled" if filled >= requested else "partially_filled",
                    broker_order_id=broker_order_id,
                    fill_quantity=canonical_decimal(filled),
                    outcome="FILL",
                )
        return result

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
            ),
            handoff_id=claim.handoff_id,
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
            ),
            handoff_id=claim.handoff_id,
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
            ),
            handoff_id=claim.handoff_id,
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
        if verified.genuine_broker_native_oco or not verified.synthetic_boundary:
            raise Lane2ARejected("BROKER_NATIVE_OCO_UNSUPPORTED")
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
            ),
            handoff_id=claim.handoff_id,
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
            ),
            handoff_id=claim.handoff_id,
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
            ),
            handoff_id=claim.handoff_id,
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
            ),
            handoff_id=claim.handoff_id,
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
            ),
            handoff_id=claim.handoff_id,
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
            ),
            handoff_id=claim.handoff_id,
        )

    def read_position(self, instruction_id: str) -> Any:
        handoff_id = self._require_handoff_id(instruction_id)
        return self._transact(
            lambda connection: self._consumer.read_position_accounting(connection, handoff_id),
            handoff_id=handoff_id,
        )

    def reconstruct_after_restart(self, instruction_id: str) -> dict[str, object]:
        """Rebuild durable state from a new connection after commit."""

        record = self.restart_view(instruction_id)
        position = self.read_position(instruction_id)
        observation = self._oco_observations.get(instruction_id)
        handoff_id = self._require_handoff_id(instruction_id)

        def _protected(connection: Connection) -> dict[str, object]:
            recovered = dict(self._consumer.reconcile_handoff_view(connection, handoff_id))
            economics = self._consumer.read_observed_fill_economics(connection, handoff_id)
            protected = self._fresh_process_view(connection, handoff_id)
            if protected is not None and getattr(protected, "admission_digest", None):
                recovered["admission_digest"] = str(protected.admission_digest)
            canonical = self._canonical_lane4_contracts(connection, recovered)
            return {
                "recovered": recovered,
                "economics": economics,
                "protected": protected,
                "canonical": canonical,
            }

        loaded = self._transact(_protected, handoff_id=handoff_id)
        recovered = loaded["recovered"]
        protected = loaded["protected"]
        canonical = loaded["canonical"]
        if not isinstance(recovered, Mapping):
            raise Lane2ARejected("DURABLE_ADMISSION_REQUIRED")
        if not isinstance(canonical, Mapping):
            raise Lane2ARejected("CLOSE_CAPACITY_CONTRACT_MISMATCH")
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
            "synthetic_oco_observation": observation is not None
            and observation.synthetic_boundary
            and not observation.genuine_broker_native_oco,
            "receipt_digest": (
                recovered.get("receipt_digest")
                if recovered.get("receipt_digest") not in {None, ""}
                else getattr(protected, "receipt_digest", None)
            ),
            "authorization_ref": (
                recovered.get("authorization_ref")
                if recovered.get("authorization_ref") not in {None, ""}
                else getattr(protected, "authorization_ref", None)
            ),
            "max_notional": (
                recovered.get("max_notional")
                if recovered.get("max_notional") not in {None, ""}
                else getattr(protected, "max_notional", None)
            ),
            "account_binding": (
                recovered.get("account_binding")
                if recovered.get("account_binding") not in {None, ""}
                else getattr(protected, "account_binding", None)
            ),
            "broker_idempotency_identity": (
                recovered.get("broker_idempotency_identity")
                if recovered.get("broker_idempotency_identity") not in {None, ""}
                else getattr(protected, "broker_idempotency_identity", None)
            ),
            "lease_restored": False
            if protected is None
            else bool(getattr(protected, "lease_restored", False)),
            "require_fresh_reconciliation_claim": False
            if protected is None
            else bool(getattr(protected, "require_fresh_reconciliation_claim", False)),
            "fill_economics": loaded["economics"],
            "protection_state": None
            if protected is None
            else getattr(protected, "protection_state", None),
            "parent_broker_order_id": None
            if protected is None
            else getattr(protected, "parent_broker_order_id", None),
            "close_capacity_contract": canonical.get("close_capacity_contract"),
            "execution_economics_contract": canonical.get("execution_economics_contract"),
            "close_capacity_policy_accepted": canonical.get(
                "close_capacity_policy_accepted"
            ),
        }

    def inspect_admission_capacity(self, instruction_id: str | None = None) -> Any:
        """Consume canonical Lane 4 close-capacity inspection. Does not admit."""

        parent_intent_id = None
        parent_digest = None
        if instruction_id is not None:
            record = self.restart_view(instruction_id)
            parent_intent_id = record.outbox_id

        def _read(connection: Connection) -> Any:
            digest = parent_digest
            if instruction_id is not None and parent_intent_id not in {None, ""}:
                identity = self._close_parent_identity(connection, instruction_id)
                digest = identity["admission_digest"]
            view = self._consumer.inspect_admission_capacity(
                connection,
                campaign_id=self._binding.campaign_id,
                account_namespace=self._binding.account_namespace,
                daily_risk_id=self._binding.daily_risk_id,
                parent_intent_id=parent_intent_id,
                parent_digest=digest,
            )
            if view.authorizes_submission:
                raise Lane2ARejected("SUBMISSION_NOT_AUTHORIZED")
            if view.daily_ceiling != 3 or view.campaign_ceiling != 8:
                raise Lane2ARejected("ADMISSION_CEILING_MISMATCH")
            return view

        return self._transact(_read)

    def _fresh_process_view(self, connection: Connection, handoff_id: str) -> Any:
        try:
            return self._consumer.reconstruct_fresh_process_lifecycle_view(
                connection, handoff_id, now=self._now()
            )
        except Exception as error:
            if getattr(error, "code", None) == "PROTECTED_LIFECYCLE_ABSENT":
                return None
            raise

    def _existing_admission_identity(
        self, connection: Connection, approval_request_id: str
    ) -> dict[str, str] | None:
        try:
            admitted = self._consumer.require_existing_admission(
                connection,
                approval_request_id,
                grant=self._operational_grant(),
            )
        except Exception as error:
            if getattr(error, "code", None) == "DURABLE_ADMISSION_REQUIRED":
                return None
            raise
        return {
            "handoff_id": str(admitted.admission.handoff_id),
            "intent_id": str(admitted.admission.intent_id),
            "client_order_id": str(admitted.admission.client_order_id),
            "account_namespace": self._binding.account_namespace,
            "account_binding": str(admitted.account_binding),
            "campaign_id": str(admitted.campaign_id),
            "campaign_binding": self._binding.campaign_binding,
        }

    def _canonical_lane4_contracts(
        self, connection: Connection, recovered: Mapping[str, object]
    ) -> dict[str, object]:
        close = close_capacity_module()
        economics = importlib.import_module("swingtrade.execution_ledger_paper_economics")
        if close.CONTRACT_VERSION != CLOSE_CAPACITY_CONTRACT:
            raise Lane2ARejected("CLOSE_CAPACITY_CONTRACT_MISMATCH")
        if economics.CONTRACT_VERSION != "lane4.execution_economics.2":
            raise Lane2ARejected("EXECUTION_ECONOMICS_CONTRACT_MISMATCH")
        intent_id = recovered.get("intent_id")
        digest = recovered.get("admission_digest")
        terminal = None
        close_capacity = None
        if intent_id not in {None, ""} and digest not in {None, ""}:
            ledger = importlib.import_module("swingtrade.execution_ledger")
            try:
                close_capacity = recover_parent_close_capacity(
                    connection, str(intent_id), str(digest)
                )
            except Lane2ARejected:
                close_capacity = None
            try:
                terminal = economics.recover_terminal_economics(
                    connection, str(intent_id), str(digest)
                )
            except (
                ledger.LedgerConflict,
                ledger.LedgerRejected,
                ledger.LedgerUnavailable,
            ):
                terminal = None
        return {
            "close_capacity_contract": close.CONTRACT_VERSION,
            "execution_economics_contract": economics.CONTRACT_VERSION,
            "close_capacity_policy_accepted": bool(close.close_capacity_policy_accepted()),
            "writer_terminal_economics": terminal,
            "close_capacity": close_capacity,
        }

    def _operational_grant(self) -> Any:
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

    def _persist_parent_identity(self, instruction_id: str, broker_order_id: str) -> None:
        handoff_id = self._require_handoff_id(instruction_id)

        def _write(connection: Connection) -> None:
            try:
                self._consumer.persist_parent_broker_identity(
                    connection,
                    handoff_id,
                    broker_order_id=broker_order_id,
                    recorded_at=self._now(),
                )
            except Exception as error:
                if getattr(error, "code", None) != "PROTECTED_LIFECYCLE_ABSENT":
                    raise

        self._transact(_write, handoff_id=handoff_id)

    def consume_close_capacity_after_parent_fill(
        self,
        instruction_id: str,
        broker_payload: Mapping[str, object],
        *,
        account_id: str,
        campaign_id: str,
    ) -> tuple[Any, ...]:
        """Parse the nested parent, persist Lane 2 receipts, then reserve.

        Production policy remains denied. Isolated tests may enable policy
        in-process. This method does not enter the producer context.
        """

        if not policy_accepted():
            return ()
        identity_holder: dict[str, str] = {}

        def _parent(connection: Connection) -> dict[str, Any]:
            identity = self._close_parent_identity(connection, instruction_id)
            identity_holder.update(identity)
            paper = importlib.import_module("swingtrade.execution_ledger_paper")
            found = paper._find_intent(connection, identity["intent_id"])
            if found is None:
                raise Lane2ARejected("DURABLE_ADMISSION_REQUIRED")
            return dict(found)

        parent = self._transact(_parent, handoff_id=self._require_handoff_id(instruction_id))
        observed_at = self._transact(
            lambda connection: later_observation_time(
                connection,
                identity_holder["intent_id"],
                self._observation_time(),
            ),
            handoff_id=self._require_handoff_id(instruction_id),
        )
        observation = authenticated_parent_observation(
            _nested_parse_body(broker_payload, observed_at=observed_at),
            observed_at=observed_at,
            session_id=self._binding.session_id,
            campaign_id=campaign_id,
            account_id=account_id,
        )
        intent = paper_intent_from_parent(parent)
        order = self._original_instruction_order(
            intent,
            instruction_id=instruction_id,
            account_id=account_id,
            campaign_id=campaign_id,
            session_id=self._binding.session_id,
        )

        def _receipts(connection: Connection) -> tuple[Any, ...]:
            return persist_producer_receipts(
                connection,
                order=order,
                intent=intent,
                digest=identity_holder["admission_digest"],
                observation=observation,
                broker_client_order_id=str(observation.client_order_id),
            )

        receipts = self._transact(
            _receipts, handoff_id=self._require_handoff_id(instruction_id)
        )
        if not receipts:
            raise Lane2ARejected("BROKER_EVIDENCE_REQUIRED")

        def _coverage(connection: Connection) -> tuple[str, bool]:
            return durable_oco_coverage(
                connection,
                identity_holder["intent_id"],
                str(observation.broker_order_id),
            )

        coverage_group, coverage_verified = self._transact(
            _coverage, handoff_id=self._require_handoff_id(instruction_id)
        )
        reserved: list[Any] = []
        reservation_ids: dict[str, str] = {}
        for receipt in receipts:
            role = f"child_{receipt.broker_order_id}"
            reserved.append(
                self.reserve_close_capacity(
                    instruction_id,
                    role=role,
                    quantity=Decimal(str(receipt.quantity)),
                    broker_order_id=str(receipt.broker_order_id),
                    coverage_group=coverage_group,
                    coverage_verified=coverage_verified,
                )
            )
            reservation_ids[str(receipt.broker_order_id)] = close_reservation_id(
                instruction_id, role
            )

        def _terminal_receipts(connection: Connection) -> tuple[Any, ...]:
            return persist_producer_receipts(
                connection,
                order=order,
                intent=intent,
                digest=identity_holder["admission_digest"],
                observation=observation,
                broker_client_order_id=str(observation.client_order_id),
                reservation_ids=reservation_ids,
            )

        self._transact(_terminal_receipts, handoff_id=self._require_handoff_id(instruction_id))
        return tuple(reserved)

    def observe_close_capacity_children(
        self,
        instruction_id: str,
        broker_payload: Mapping[str, object],
        *,
        account_id: str,
        campaign_id: str,
    ) -> tuple[Any, ...]:
        """Re-observe authenticated children and persist producer terminal receipts."""

        if not policy_accepted():
            return ()
        identity_holder: dict[str, str] = {}

        def _parent(connection: Connection) -> dict[str, Any]:
            identity = self._close_parent_identity(connection, instruction_id)
            identity_holder.update(identity)
            paper = importlib.import_module("swingtrade.execution_ledger_paper")
            found = paper._find_intent(connection, identity["intent_id"])
            if found is None:
                raise Lane2ARejected("DURABLE_ADMISSION_REQUIRED")
            return dict(found)

        parent = self._transact(_parent, handoff_id=self._require_handoff_id(instruction_id))
        bound_account = account_id or self._binding.account_namespace
        bound_campaign = campaign_id or self._binding.campaign_id
        observed_at = self._transact(
            lambda connection: later_observation_time(
                connection,
                identity_holder["intent_id"],
                self._observation_time(),
            ),
            handoff_id=self._require_handoff_id(instruction_id),
        )
        observation = authenticated_parent_observation(
            _nested_parse_body(broker_payload, observed_at=observed_at),
            observed_at=observed_at,
            session_id=self._binding.session_id,
            campaign_id=bound_campaign,
            account_id=bound_account,
        )
        intent = paper_intent_from_parent(parent)
        order = self._original_instruction_order(
            intent,
            instruction_id=instruction_id,
            account_id=bound_account,
            campaign_id=bound_campaign,
            session_id=self._binding.session_id,
        )
        reservation_ids = {
            str(leg.broker_order_id): close_reservation_id(
                instruction_id, f"child_{leg.broker_order_id}"
            )
            for leg in getattr(observation, "nested_legs", ())
        }

        def _receipts(connection: Connection) -> tuple[Any, ...]:
            return persist_producer_receipts(
                connection,
                order=order,
                intent=intent,
                digest=identity_holder["admission_digest"],
                observation=observation,
                broker_client_order_id=str(observation.client_order_id),
                reservation_ids=reservation_ids,
            )

        return self._transact(_receipts, handoff_id=self._require_handoff_id(instruction_id))

    def reserve_close_capacity(
        self,
        instruction_id: str,
        *,
        role: str,
        quantity: Decimal,
        broker_order_id: str,
        coverage_group: str = "",
        coverage_verified: bool = False,
    ) -> Any:
        def _write(connection: Connection) -> Any:
            identity = self._close_parent_identity(connection, instruction_id)
            return record_protective_reservation(
                connection,
                reservation_id=close_reservation_id(instruction_id, role),
                parent_intent_id=identity["intent_id"],
                quantity=quantity,
                broker_order_id=broker_order_id,
                account_binding=self._binding.account_binding,
                coverage_group=coverage_group,
                coverage_verified=coverage_verified,
            )

        return self._transact(_write, handoff_id=self._require_handoff_id(instruction_id))

    def release_close_capacity(
        self,
        instruction_id: str,
        *,
        role: str,
        quantity: Decimal,
        broker_order_id: str,
        broker_status: str,
        coverage_group: str = "",
        coverage_verified: bool = False,
    ) -> Any:
        close = close_capacity_module()

        def _write(connection: Connection) -> Any:
            identity = self._close_parent_identity(connection, instruction_id)
            reservation_id = close_reservation_id(instruction_id, role)
            reservation = close.CloseReservation(
                reservation_id=reservation_id,
                parent_intent_id=identity["intent_id"],
                quantity=quantity,
                coverage_group=coverage_group,
                coverage_verified=coverage_verified,
                broker_order_id=broker_order_id,
                account_binding=self._binding.account_binding,
            )
            existing = stored_release_document(
                connection, identity["intent_id"], reservation_id
            )
            if existing is not None:
                if (
                    str(existing.get("broker_status") or "") != broker_status
                    or str(existing.get("broker_order_id") or "") != broker_order_id
                ):
                    raise Lane2ARejected("CLOSE_CAPACITY_CONFLICT")
                return reservation
            if not policy_accepted():
                return release_protective_reservation(
                    connection,
                    reservation,
                    broker_status=broker_status,
                    observation_id=reservation_id,
                )
            observation_id = stored_terminal_observation_id(
                connection, identity["intent_id"], reservation_id
            )
            return release_protective_reservation(
                connection,
                reservation,
                broker_status=broker_status,
                observation_id=observation_id,
            )

        return self._transact(_write, handoff_id=self._require_handoff_id(instruction_id))

    def recover_close_capacity_view(self, instruction_id: str) -> Any:
        def _read(connection: Connection) -> Any:
            identity = self._close_parent_identity(connection, instruction_id)
            require_parent_close_capacity_reconciled(
                connection, identity["intent_id"], identity["admission_digest"]
            )
            return recover_parent_close_capacity(
                connection, identity["intent_id"], identity["admission_digest"]
            )

        return self._transact(_read, handoff_id=self._require_handoff_id(instruction_id))

    def require_additional_close_admission(
        self,
        instruction_id: str,
        quantity: Decimal,
        *,
        broker_position_qty: Decimal | None,
    ) -> Any:
        """Refuse another close unless authenticated remaining position allows it."""

        record = self.restart_view(instruction_id)
        if record.blocked_reason in {
            "EXECUTION_FROZEN",
            "POSITION_RECONCILIATION_REQUIRED",
            "CANCEL_UNCERTAIN_FREEZE",
        }:
            raise Lane2ARejected("UNSAFE_ADDITIONAL_CLOSE")
        if record.protection_state in {"FROZEN", "CANCEL_UNCERTAIN", "UNKNOWN"}:
            raise Lane2ARejected("UNSAFE_ADDITIONAL_CLOSE")
        position = self.read_position(instruction_id)
        if position.execution_frozen:
            raise Lane2ARejected("UNSAFE_ADDITIONAL_CLOSE")
        if position.open_position <= 0:
            raise Lane2ARejected("POSITION_ALREADY_CLOSED")
        if broker_position_qty is None:
            raise Lane2ARejected("POSITION_RECONCILIATION_REQUIRED")
        if broker_position_qty != position.open_position:
            raise Lane2ARejected("POSITION_RECONCILIATION_REQUIRED")
        if quantity <= 0 or quantity > position.remaining_available_exit_qty:
            raise Lane2ARejected("OVERFILL_DENIED")
        if quantity > position.open_position or quantity > broker_position_qty:
            raise Lane2ARejected("OVERSELL_DENIED")
        if policy_accepted():
            view = self.recover_close_capacity_view(instruction_id)
            remaining = Decimal(str(view.remaining_close_quantity))
            reserved = Decimal(str(view.reserved_quantity))
            unresolved = Decimal(str(view.unresolved_quantity))
            if unresolved > 0:
                raise Lane2ARejected("UNSAFE_ADDITIONAL_CLOSE")
            if quantity > remaining + reserved:
                raise Lane2ARejected("OVERSELL_DENIED")
            if quantity > broker_position_qty:
                raise Lane2ARejected("OVERSELL_DENIED")
        return position

    def _close_parent_identity(
        self, connection: Connection, instruction_id: str
    ) -> dict[str, str]:
        handoff_id = self._require_handoff_id(instruction_id)
        recovered = self._consumer.reconcile_handoff_view(connection, handoff_id)
        protected = self._fresh_process_view(connection, handoff_id)
        digest = None if protected is None else getattr(protected, "admission_digest", None)
        intent_id = recovered.get("intent_id")
        if digest in {None, ""} or intent_id in {None, ""}:
            raise Lane2ARejected("DURABLE_ADMISSION_REQUIRED")
        return {
            "intent_id": str(intent_id),
            "admission_digest": str(digest),
            "client_order_id": str(recovered.get("client_order_id") or ""),
        }

    def _original_instruction_order(
        self,
        intent: Any,
        *,
        instruction_id: str,
        account_id: str,
        campaign_id: str,
        session_id: str,
    ) -> Any:
        """Supply original STATSEDGE instruction fields. Do not mint a new identity."""

        if instruction_id not in self._handoffs:
            self.recover_durable(instruction_id)
        handoff = self._handoffs.get(instruction_id)
        if handoff is None:
            raise Lane2ARejected("ORIGINAL_INSTRUCTION_REQUIRED")
        if handoff.source_instruction_id == "" or handoff.source_content_digest == "":
            raise Lane2ARejected("ORIGINAL_INSTRUCTION_REQUIRED")
        if handoff.source_content_digest == "direct_aapl":
            raise Lane2ARejected("STATSEDGE_PROVENANCE_REQUIRED")
        return _producer_order(
            intent,
            account_id=account_id,
            campaign_id=campaign_id,
            session_id=session_id,
            source_instruction_id=handoff.source_instruction_id,
            source_content_digest=handoff.source_content_digest,
        )

    def persist_broker_position_observation(
        self,
        instruction_id: str,
        *,
        observation_id: str,
        evidence_kind: str,
        broker_position_qty: str | None,
    ) -> Any:
        handoff_id = self._require_handoff_id(instruction_id)
        return self._transact(
            lambda connection: self._consumer.persist_broker_position_observation(
                connection,
                handoff_id,
                observation_id=observation_id,
                account_binding=self._binding.account_binding,
                evidence_kind=evidence_kind,
                broker_position_qty=broker_position_qty,
                observed_at=self._now(),
            ),
            handoff_id=handoff_id,
        )

    def confirm_broker_ledger_terminal_agreement(self, instruction_id: str) -> Any:
        handoff_id = self._require_handoff_id(instruction_id)
        return self._transact(
            lambda connection: self._consumer.confirm_broker_ledger_terminal_agreement(
                connection,
                handoff_id,
                recorded_at=self._now(),
            ),
            handoff_id=handoff_id,
        )

    def persist_protection_event(
        self,
        instruction_id: str,
        *,
        kind: str,
        payload: Mapping[str, object],
    ) -> None:
        handoff_id = self._require_handoff_id(instruction_id)

        def _write(connection: Connection) -> None:
            try:
                self._consumer.persist_protection_event(
                    connection,
                    handoff_id,
                    kind=kind,
                    payload=dict(payload),
                    recorded_at=self._now(),
                )
            except Exception as error:
                if getattr(error, "code", None) != "PROTECTED_LIFECYCLE_ABSENT":
                    raise

        self._transact(_write, handoff_id=handoff_id)

    def _persist_protection_observation(
        self, instruction_id: str, protection_state: str, kwargs: Mapping[str, object]
    ) -> None:
        kind = {
            "PROTECTED": "ACTIVATED",
            "PROTECTION_PENDING": "BROKER_ACCEPTED",
            "PROTECTION_GAP": "GAP",
            "MISSING_PROTECTIVE_CHILD": "MISSING",
            "CLOSED": "POSITION_FLAT",
            "UNRESOLVED": "UNKNOWN",
            "EXIT_PARTIALLY_FILLED": "ACTIVATED",
        }.get(protection_state)
        if kind is None:
            return
        handoff_id = self._require_handoff_id(instruction_id)
        payload = {
            "protection_state": protection_state,
            "blocked_reason": kwargs.get("blocked_reason"),
        }

        def _write(connection: Connection) -> None:
            try:
                self._consumer.persist_protection_event(
                    connection,
                    handoff_id,
                    kind=kind,
                    payload=payload,
                    recorded_at=self._now(),
                )
            except Exception as error:
                if getattr(error, "code", None) != "PROTECTED_LIFECYCLE_ABSENT":
                    raise

        self._transact(_write, handoff_id=handoff_id)

    def _accounting_module(self) -> ModuleType:
        return importlib.import_module("swingtrade.lane4a.accounting")

    def _require_handoff_id(self, instruction_id: str) -> str:
        handoff_id = self._handoff_ids.get(instruction_id)
        if handoff_id is None:
            self.recover_durable(instruction_id)
            handoff_id = self._handoff_ids.get(instruction_id)
        if handoff_id is None:
            raise Lane2ARejected("DURABLE_ADMISSION_REQUIRED")
        return handoff_id

    def _require_claim(self, instruction_id: str) -> Any:
        claim = self._claims.get(instruction_id)
        if claim is None:
            if instruction_id not in self._handoff_ids:
                self.recover_durable(instruction_id)
            claim = self._claims.get(instruction_id)
        if claim is None:
            raise Lane2ARejected("CLAIM_REQUIRED")
        return claim

    def _record_observation(
        self,
        instruction_id: str,
        *,
        event_id: str,
        broker_status: str,
        broker_order_id: str,
        fill_quantity: str,
        outcome: str,
    ) -> None:
        claim = self._require_claim(instruction_id)
        broker = importlib.import_module("swingtrade.lane4a.broker")
        observed_at = self._now().strftime("%Y-%m-%dT%H:%M:%SZ")

        def _write(connection: Connection) -> None:
            broker.record_broker_observation(
                connection,
                claim.handoff_id,
                event_id=event_id,
                broker_status=broker_status,
                broker_order_id=broker_order_id,
                fill_quantity=fill_quantity,
                observed_at=observed_at,
                outcome=outcome,
                lease_owner=claim.lease_owner,
                claim_generation=claim.claim_generation,
                now=self._now(),
            )

        self._transact(_write, handoff_id=claim.handoff_id)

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
            fresh = self._fresh_process_view(connection, handoff_id)
            if fresh is None:
                return []
            return [dict(item) for item in fresh.reservations]

        rows = self._transact(_read, handoff_id=handoff_id)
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
            stored_binding = str(row.get("account_binding") or self._binding.account_binding)
            if stored_binding != self._binding.account_binding:
                raise Lane2ARejected("ACCOUNT_BINDING_MISMATCH")
            if str(row.get("client_order_id") or "") != client_id:
                raise Lane2ARejected("NATIVE_OCO_EVIDENCE_REQUIRED")
            bound = str(row.get("broker_order_id") or "")
            if bound not in {"", broker_id}:
                raise Lane2ARejected("BROKER_IDENTITY_CONFLICT")
            group = str(row.get("coverage_group") or "")
            if group not in {"", coverage_group}:
                raise Lane2ARejected("NATIVE_OCO_EVIDENCE_REQUIRED")

    def _transact(
        self, operation: Callable[[Connection], T], *, handoff_id: str | None = None
    ) -> T:
        connection = self._engine.connect()
        transaction = connection.begin()
        before = (
            _handoff_safety_snapshot(connection, handoff_id) if handoff_id is not None else None
        )
        try:
            result = operation(connection)
            try:
                transaction.commit()
            except Exception as error:
                raise Lane2ARejected("LEDGER_COMMIT_UNCERTAIN") from error
            return result
        except Exception as error:
            if isinstance(error, Lane2ARejected) and error.reason == "LEDGER_COMMIT_UNCERTAIN":
                raise
            after = (
                _handoff_safety_snapshot(connection, handoff_id)
                if handoff_id is not None
                else None
            )
            if (
                handoff_id is not None
                and before is not None
                and after is not None
                and _new_safety_evidence(before, after)
            ):
                try:
                    transaction.commit()
                except Exception as commit_error:
                    raise Lane2ARejected("LEDGER_COMMIT_UNCERTAIN") from commit_error
            else:
                transaction.rollback()
            raise
        finally:
            connection.close()


def _extend_package_root(root: str, *, marker: str, prepend: bool) -> None:
    import sys
    from pathlib import Path

    if root == "":
        return
    src = Path(root) / "src"
    marker_path = src / "swingtrade" / marker
    if not marker_path.exists():
        raise Lane2ARejected("LANE4A_RUNTIME_UNAVAILABLE")
    if str(src) not in sys.path:
        sys.path.append(str(src))
    import swingtrade

    package_root = str(src / "swingtrade")
    paths = [str(item) for item in swingtrade.__path__]
    if package_root in paths:
        if prepend:
            swingtrade.__path__.remove(package_root)
            swingtrade.__path__.insert(1 if swingtrade.__path__ else 0, package_root)
        return
    if prepend:
        swingtrade.__path__.insert(1 if swingtrade.__path__ else 0, package_root)
    else:
        swingtrade.__path__.append(package_root)


def _bind_lane4_close_capacity_v5() -> None:
    import importlib.util
    import os
    import sys
    from pathlib import Path

    root = os.environ.get(
        "LANE4_SOURCE_ROOT", r"D:\SwingTrade\lane4-bracket-indep-24b2b7f"
    )
    close_path = Path(root) / "src" / "swingtrade" / "execution_ledger_paper_close.py"
    if not close_path.is_file():
        raise Lane2ARejected("CLOSE_CAPACITY_CONTRACT_MISMATCH")
    existing = sys.modules.get("swingtrade.execution_ledger_paper_close")
    if existing is not None and getattr(existing, "CONTRACT_VERSION", None) == (
        "lane4.close_capacity.7"
    ):
        return
    spec = importlib.util.spec_from_file_location(
        "swingtrade.execution_ledger_paper_close",
        close_path,
    )
    if spec is None or spec.loader is None:
        raise Lane2ARejected("CLOSE_CAPACITY_CONTRACT_MISMATCH")
    module = importlib.util.module_from_spec(spec)
    sys.modules["swingtrade.execution_ledger_paper_close"] = module
    spec.loader.exec_module(module)


def _extend_combined_lane4a_path() -> None:
    """Load Lane 4 .7, Lane 2 producer, and Lane 4A beside Lane 2A."""

    import os

    _bind_lane4_close_capacity_v5()
    _extend_package_root(
        os.environ.get("LANE2_SOURCE_ROOT", r"D:\SwingTrade\lane2-63d0f19-readonly"),
        marker="alpaca_paper_close_capacity_producer.py",
        prepend=False,
    )
    lane4a_root = os.environ.get("LANE4A_SOURCE_ROOT", "")
    if lane4a_root == "":
        return
    _extend_package_root(lane4a_root, marker="lane4a", prepend=False)


def _optional_price(value: object) -> Decimal | None:
    if value in {None, ""}:
        return None
    price = Decimal(str(value))
    if not price.is_finite() or price <= 0:
        raise Lane2ARejected("FILL_PRICE_REJECTED")
    return price


def _observation_event_id(instruction_id: str, kind: str) -> str:
    cleaned = "".join(
        char if char.isalnum() or char == "_" else "_" for char in instruction_id.lower()
    )
    token = f"lane2a_{kind}_{cleaned}"
    if len(token) < 8:
        token = f"{token}_event"
    return token[:64]


def _nested_parse_body(
    payload: Mapping[str, object], *, observed_at: datetime
) -> dict[str, object]:
    stamp = observed_at.strftime("%Y-%m-%dT%H:%M:%SZ")
    body = dict(payload)
    body.setdefault("created_at", stamp)
    body.setdefault("updated_at", stamp)
    filled = Decimal(str(body.get("filled_qty") or "0"))
    if filled > 0:
        body.setdefault("filled_at", stamp)
        if body.get("filled_avg_price") in {None, ""} and body.get("limit_price") not in {
            None,
            "",
        }:
            body["filled_avg_price"] = body.get("limit_price")
    legs = body.get("legs")
    if isinstance(legs, list):
        enriched: list[dict[str, object]] = []
        for item in legs:
            if not isinstance(item, dict):
                continue
            leg = dict(item)
            if str(leg.get("leg") or "") == "stop_loss":
                leg.setdefault("type", "stop")
            if str(leg.get("leg") or "") == "take_profit":
                leg.setdefault("type", "limit")
            leg.setdefault("side", "sell")
            leg.setdefault("symbol", body.get("symbol", "AAPL"))
            enriched.append(leg)
        body["legs"] = enriched
    return body


def _producer_order(
    intent: Any,
    *,
    account_id: str,
    campaign_id: str,
    session_id: str,
    source_instruction_id: str,
    source_content_digest: str,
) -> Any:
    """Build the original STATSEDGE order. Stored broker identity is not minted here."""

    if source_instruction_id == "" or source_content_digest == "":
        raise Lane2ARejected("ORIGINAL_INSTRUCTION_REQUIRED")
    lifecycle = importlib.import_module("swingtrade.alpaca_paper_lifecycle")
    return lifecycle.ApprovedOrder(
        symbol=str(intent.symbol),
        side=str(intent.side),
        quantity=intent.quantity,
        limit_price=intent.limit_price,
        order_type="LIMIT",
        time_in_force="DAY",
        campaign_id=campaign_id,
        account_id=account_id,
        session_id=session_id,
        host="paper-api.alpaca.markets",
        track="STATSEDGE",
        provenance_id=source_content_digest,
        instruction_id=source_instruction_id,
    )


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


def _lock_approval_request(connection: Connection, approval_request_id: str) -> None:
    row = connection.execute(
        text(
            "SELECT approval_request_id FROM lane4a_approval_requests "
            "WHERE approval_request_id = :id FOR UPDATE"
        ),
        {"id": approval_request_id},
    ).first()
    if row is None:
        raise Lane2ARejected("REQUEST_ABSENT")


def _lock_handoff_row(connection: Connection, handoff_id: str) -> None:
    row = connection.execute(
        text(
            "SELECT handoff_id FROM lane4a_execution_handoffs "
            "WHERE handoff_id = :id FOR UPDATE"
        ),
        {"id": handoff_id},
    ).first()
    if row is None:
        raise Lane2ARejected("DURABLE_ADMISSION_REQUIRED")


def _lookup_instruction(connection: Connection, instruction_id: str) -> dict[str, Any] | None:
    row = (
        connection.execute(
            text(
                "SELECT r.approval_request_id, r.source_instruction_id, "
                "r.source_content_digest, r.campaign_id, r.completion_revision, "
                "r.attended_confirmed, r.revoked, rec.approval_receipt_id, "
                "rec.economics_digest, h.handoff_id, h.intent_id, h.client_order_id, "
                "h.lease_owner, h.claim_generation, h.lease_expires_at, h.broker_state, "
                "h.account_namespace, h.account_binding, h.campaign_binding, "
                "h.admission_digest, h.consumed, h.receipt_digest, h.max_notional, "
                "h.authorization_ref, h.broker_idempotency_identity "
                "FROM lane4a_approval_requests r "
                "JOIN lane4a_approval_receipts rec "
                "ON rec.approval_request_id = r.approval_request_id "
                "LEFT JOIN lane4a_execution_handoffs h "
                "ON h.approval_receipt_id = rec.approval_receipt_id "
                "WHERE r.source_instruction_id = :id"
            ),
            {"id": instruction_id},
        )
        .mappings()
        .first()
    )
    if row is None:
        return None
    return dict(row)


def _require_caller_matches_stored_approval(
    handoff: ApprovedTradeHandoff,
    snapshot: Any,
    stored: Mapping[str, Any],
    stored_digest: str,
) -> None:
    if handoff.approval_request_id != snapshot.approval_request_id:
        raise Lane2ARejected("APPROVAL_IDENTITY_MISMATCH")
    if handoff.source_instruction_id != snapshot.source_instruction_id:
        raise Lane2ARejected("SOURCE_IDENTITY_MISMATCH")
    if handoff.source_content_digest != snapshot.source_content_digest:
        raise Lane2ARejected("SOURCE_IDENTITY_MISMATCH")
    if handoff.completion_revision != snapshot.completion_revision:
        raise Lane2ARejected("APPROVAL_REVISION_CONFLICT")
    if handoff.campaign_id != snapshot.campaign_id:
        raise Lane2ARejected("CAMPAIGN_BINDING_MISMATCH")
    if handoff.approval_receipt_digest != stored_digest:
        raise Lane2ARejected("RECEIPT_DIGEST_MISMATCH")
    if handoff.upstream_digest() != lane3a_economics_digest(handoff):
        raise Lane2ARejected("UPSTREAM_DIGEST_MISMATCH")
    _require_equal(
        handoff.source_fingerprint, stored.get("source_fingerprint"), "SOURCE_IDENTITY_MISMATCH"
    )
    _require_equal(
        handoff.approval_identity, stored.get("approval_identity"), "APPROVAL_IDENTITY_MISMATCH"
    )
    _require_equal(handoff.instrument, stored.get("instrument"), "ECONOMICS_MISMATCH")
    _require_equal(handoff.side, stored.get("side"), "ECONOMICS_MISMATCH")
    _require_equal(
        canonical_decimal(handoff.quantity), stored.get("quantity"), "ECONOMICS_MISMATCH"
    )
    _require_equal(handoff.entry_order_type, stored.get("entry_order_type"), "ECONOMICS_MISMATCH")
    _require_equal(
        canonical_decimal(handoff.entry_limit_price),
        stored.get("entry_limit_price"),
        "ECONOMICS_MISMATCH",
    )
    _require_equal(handoff.time_in_force, stored.get("time_in_force"), "ECONOMICS_MISMATCH")
    _require_equal(handoff.host, stored.get("host"), "HOST_DENIED")
    stored_stop = stored.get("stop_loss_price")
    caller_stop = (
        None if handoff.stop_loss_price is None else canonical_decimal(handoff.stop_loss_price)
    )
    if caller_stop != stored_stop:
        raise Lane2ARejected("ECONOMICS_MISMATCH")
    stored_trigger = stored.get("stop_trigger_type")
    caller_trigger = handoff.stop_trigger_type or "NONE"
    if stored_trigger in {None, ""}:
        stored_trigger = "NONE"
    if caller_trigger != stored_trigger:
        raise Lane2ARejected("ECONOMICS_MISMATCH")
    if _canonical_targets(handoff) != _stored_targets(stored.get("take_profit_targets")):
        raise Lane2ARejected("ECONOMICS_MISMATCH")
    if _canonical_rules(handoff) != _stored_rules(stored.get("time_rules")):
        raise Lane2ARejected("ECONOMICS_MISMATCH")
    if not _same_instant(handoff.entry_valid_until, stored.get("entry_valid_until")):
        raise Lane2ARejected("ECONOMICS_MISMATCH")
    if not _same_instant(handoff.approval_expiration, stored.get("approval_expiration")):
        raise Lane2ARejected("ECONOMICS_MISMATCH")


def _require_caller_matches_admission(
    handoff: ApprovedTradeHandoff,
    admitted: Mapping[str, str],
    binding: Lane4AConsumerBinding,
) -> None:
    if handoff.durable_admission_id != admitted["handoff_id"]:
        raise Lane2ARejected("ADMISSION_IDENTITY_MISMATCH")
    if handoff.outbox_delivery_id != admitted["intent_id"]:
        raise Lane2ARejected("OUTBOX_IDENTITY_MISMATCH")
    if handoff.account_id != admitted["account_namespace"]:
        raise Lane2ARejected("ACCOUNT_IDENTITY_MISMATCH")
    if admitted["account_binding"] != binding.account_binding:
        raise Lane2ARejected("ACCOUNT_BINDING_MISMATCH")
    if admitted["campaign_id"] != binding.campaign_id:
        raise Lane2ARejected("CAMPAIGN_BINDING_MISMATCH")
    if handoff.campaign_id != admitted["campaign_id"]:
        raise Lane2ARejected("CAMPAIGN_BINDING_MISMATCH")


def _reconstruct_handoff(
    row: Mapping[str, Any],
    economics: Mapping[str, Any],
    account: Mapping[str, str],
    recovered: Mapping[str, object] | None = None,
) -> ApprovedTradeHandoff:
    stored = economics["canonical_economics"]
    quantity = Decimal(str(stored["quantity"]))
    price = Decimal(str(stored["entry_limit_price"]))
    recovered = recovered or {}
    stored_notional = recovered.get("max_notional", row.get("max_notional"))
    stored_auth = recovered.get("authorization_ref", row.get("authorization_ref"))
    stored_idem = recovered.get(
        "broker_idempotency_identity", row.get("broker_idempotency_identity")
    )
    stored_receipt = recovered.get("receipt_digest", row.get("receipt_digest"))
    if stored_notional in {None, ""}:
        raise Lane2ARejected("MAX_NOTIONAL_ABSENT")
    if stored_auth in {None, ""}:
        raise Lane2ARejected("AUTHORIZATION_REF_ABSENT")
    if stored_idem in {None, ""}:
        raise Lane2ARejected("BROKER_IDEMPOTENCY_ABSENT")
    if stored_receipt in {None, ""}:
        raise Lane2ARejected("RECEIPT_DIGEST_ABSENT")
    stop = stored.get("stop_loss_price")
    trigger = stored.get("stop_trigger_type")
    targets = tuple(
        ProfitTarget(
            rank=index,
            price=Decimal(str(item["price"])),
            quantity=None if item.get("quantity") is None else Decimal(str(item["quantity"])),
            percent=None if item.get("percent") is None else Decimal(str(item["percent"])),
        )
        for index, item in enumerate(stored.get("take_profit_targets") or (), start=1)
    )
    rules = tuple(
        TimeRule(
            kind=str(item["kind"]),
            instant=_parse_instant(item.get("instant")),
            session_date=None if item.get("session_date") is None else str(item["session_date"]),
            condition=None if item.get("condition") is None else str(item["condition"]),
        )
        for item in stored.get("time_rules") or ()
    )
    handoff = ApprovedTradeHandoff(
        schema_version="lane3a.completion.1",
        source_instruction_id=str(row["source_instruction_id"]),
        source_content_digest=str(row["source_content_digest"]),
        source_fingerprint=str(stored["source_fingerprint"]),
        completion_revision=int(row["completion_revision"]),
        approval_request_id=str(row["approval_request_id"]),
        approval_identity=str(stored["approval_identity"]),
        approval_receipt_digest=str(stored_receipt),
        approval_expiration=_parse_instant(stored.get("approval_expiration"))
        or datetime.fromisoformat(str(stored["approval_expiration"])),
        campaign_id=str(account["campaign_id"]),
        account_id=str(account["account_namespace"]),
        durable_admission_id=str(row["handoff_id"]),
        outbox_delivery_id=str(row["intent_id"]),
        instrument=str(stored["instrument"]),
        side=str(stored["side"]),
        quantity=quantity,
        entry_order_type=str(stored["entry_order_type"]),
        entry_limit_price=price,
        time_in_force=str(stored["time_in_force"]),
        entry_valid_until=_parse_instant(stored.get("entry_valid_until"))
        or datetime.fromisoformat(str(stored["entry_valid_until"])),
        max_notional=Decimal(str(stored_notional)),
        stop_loss_price=None if stop in {None, ""} else Decimal(str(stop)),
        stop_trigger_type=None if trigger in {None, "", "NONE"} else str(trigger),
        take_profit_targets=targets,
        time_rules=rules,
        host=str(stored["host"]),
        economic_authorization_ref=str(stored_auth),
        broker_idempotency_identity=str(stored_idem),
        entry_eligible=True,
        exit_eligible=True,
        attended_confirmation=bool(row["attended_confirmed"]),
        durable_approval=True,
        authenticated=True,
        gmail_callback=False,
        instruction_status="APPROVED_DURABLY_ADMITTED",
    )
    from dataclasses import replace

    return replace(handoff, upstream_approval_digest=lane3a_economics_digest(handoff))


def _claim_from_row(row: Mapping[str, Any]) -> _RecoveredClaim | None:
    owner = row.get("lease_owner")
    if owner in {None, ""}:
        return None
    return _RecoveredClaim(
        handoff_id=str(row["handoff_id"]),
        intent_id=str(row["intent_id"]),
        client_order_id=str(row["client_order_id"]),
        lease_owner=str(owner),
        claim_generation=int(row["claim_generation"]),
        broker_state=str(row["broker_state"]),
        consumed=bool(row["consumed"]),
        admission_digest=str(row.get("admission_digest") or ""),
        approval_request_id=str(row["approval_request_id"]),
    )


def _canonical_targets(
    handoff: ApprovedTradeHandoff,
) -> tuple[tuple[str, str | None, str | None], ...]:
    return tuple(
        (
            canonical_decimal(target.price),
            None if target.quantity is None else canonical_decimal(target.quantity),
            None if target.percent is None else canonical_decimal(target.percent),
        )
        for target in handoff.take_profit_targets
    )


def _stored_targets(value: object) -> tuple[tuple[str, str | None, str | None], ...]:
    if not isinstance(value, list):
        return ()
    items: list[tuple[str, str | None, str | None]] = []
    for item in value:
        if not isinstance(item, dict):
            raise Lane2ARejected("ECONOMICS_MISMATCH")
        items.append(
            (
                str(item.get("price")),
                None if item.get("quantity") is None else str(item.get("quantity")),
                None if item.get("percent") is None else str(item.get("percent")),
            )
        )
    return tuple(items)


def _canonical_rules(
    handoff: ApprovedTradeHandoff,
) -> tuple[tuple[str, str | None, str | None, str | None], ...]:
    return tuple(
        (
            rule.kind,
            None if rule.instant is None else rule.instant.isoformat(),
            rule.session_date,
            rule.condition,
        )
        for rule in handoff.time_rules
    )


def _stored_rules(value: object) -> tuple[tuple[str, str | None, str | None, str | None], ...]:
    if not isinstance(value, list):
        return ()
    items: list[tuple[str, str | None, str | None, str | None]] = []
    for item in value:
        if not isinstance(item, dict):
            raise Lane2ARejected("ECONOMICS_MISMATCH")
        items.append(
            (
                str(item.get("kind")),
                None if item.get("instant") is None else str(item.get("instant")),
                None if item.get("session_date") is None else str(item.get("session_date")),
                None if item.get("condition") is None else str(item.get("condition")),
            )
        )
    return tuple(items)


def _require_equal(caller: object, stored: object, reason: str) -> None:
    if str(caller) != str(stored):
        raise Lane2ARejected(reason)


def _same_instant(caller: datetime, stored: object) -> bool:
    parsed = _parse_instant(stored)
    if parsed is None:
        return False
    return caller == parsed or caller.isoformat() == parsed.isoformat()


def _parse_instant(value: object) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value))


def _handoff_safety_snapshot(connection: Connection, handoff_id: str) -> _SafetySnapshot:
    try:
        frozen = connection.execute(
            text(
                "SELECT execution_frozen FROM lane4a_execution_handoffs WHERE handoff_id = :id"
            ),
            {"id": handoff_id},
        ).scalar()
        kinds = connection.execute(
            text(
                "SELECT discrepancy_id, kind FROM lane4a_accounting_discrepancies "
                "WHERE handoff_id = :id"
            ),
            {"id": handoff_id},
        ).mappings()
        ids = frozenset(
            str(row["discrepancy_id"])
            for row in kinds
            if str(row["kind"]) in _SAFETY_KINDS
        )
        return _SafetySnapshot(frozen=bool(frozen), discrepancy_ids=ids)
    except SQLAlchemyError:
        return _SafetySnapshot(frozen=False, discrepancy_ids=frozenset())


def _new_safety_evidence(before: _SafetySnapshot, after: _SafetySnapshot) -> bool:
    return (after.frozen and not before.frozen) or bool(
        after.discrepancy_ids - before.discrepancy_ids
    )
