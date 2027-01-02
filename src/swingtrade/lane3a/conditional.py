"""Typed Lane 3A conditional-economics collection. Unsupported rules stay unresolved.

This module does not invent indicator definitions, accept executable
expressions, or substitute a broker-native intraday stop for a session-close
evaluation. Downstream contracts remain authoritative for execution.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from swingtrade.alpaca_paper_market_calendar import EASTERN, is_holiday
from swingtrade.lane3a.calendar_rules import require_trading_instant, session_close_instant
from swingtrade.lane3a.errors import TradeCompletionRejected
from swingtrade.lane3a.schema import TimeRule
from swingtrade.lane3a.types import FieldProvenance, TimeRuleKind

SUPPORTED_STOP_TRIGGERS = frozenset({"STOP", "STOP_LIMIT", "LAST"})
SESSION_CLOSE_STOP_TRIGGERS = frozenset({"CLOSE", "SESSION_CLOSE"})
SUPPORTED_CONDITIONS = frozenset(
    {
        "LAST_PRICE_AT_OR_BELOW_STOP",
        "LAST_PRICE_AT_OR_ABOVE_TARGET",
        "TARGET_NOT_REACHED",
        "POSITION_STILL_OPEN",
    }
)
SUPPORTED_HOLDING_UNITS = frozenset({"CALENDAR_DAY", "TRADING_SESSION"})
OPTIONAL_REPLY_KEYS = frozenset(
    {
        "TARGET_2",
        "TARGET_3",
        "TARGET_1_QTY",
        "TARGET_2_QTY",
        "TARGET_3_QTY",
        "ORDER_TYPE",
        "TIME_IN_FORCE",
        "TIME_RULE",
        "CONDITION",
        "STOP_TRIGGER",
        "HOLDING_PERIOD",
        "HOLDING_UNIT",
        "CLOSE_BY_DATE",
        "CLOSE_BY_TIME",
        "TIMEZONE",
        "CONDITIONAL_CLOSE_DATE",
        "ENTRY_CONDITION",
        "ENTRY_EXPIRES",
        "APPROVAL_EXPIRES",
    }
)


@dataclass(frozen=True)
class ConditionalCollection:
    """Operator-supplied exit and validity fields after typed validation."""

    stop_trigger_type: str
    time_rules: tuple[TimeRule, ...]
    maximum_holding_period: str | None
    unresolved_rules: tuple[str, ...]
    entry_condition: str
    timezone: str
    target_quantities: tuple[str, ...]
    executable_blocked: bool


def collect_conditional_fields(
    fields: dict[str, str],
    *,
    received_at: datetime,
    holding_start: datetime | None = None,
) -> ConditionalCollection:
    """Parse governed optional fields. Arbitrary expressions fail closed."""

    trigger = fields.get("STOP_TRIGGER", "LAST").strip().upper() or "LAST"
    unresolved: list[str] = []
    if trigger in SESSION_CLOSE_STOP_TRIGGERS:
        unresolved.append("SESSION_CLOSE_STOP_UNSUPPORTED")
        stored_trigger = "CLOSE"
    elif trigger in SUPPORTED_STOP_TRIGGERS:
        stored_trigger = trigger
    else:
        raise TradeCompletionRejected("STOP_TRIGGER_UNSUPPORTED")

    timezone = fields.get("TIMEZONE", "America/New_York").strip() or "America/New_York"
    if timezone != "America/New_York":
        raise TradeCompletionRejected("TIMEZONE_UNSUPPORTED")

    rules: list[TimeRule] = []
    if "TIME_RULE" in fields:
        rules.append(_parse_time_rule(fields["TIME_RULE"], timezone=timezone))
    if "CONDITION" in fields:
        rules.append(_parse_condition(fields["CONDITION"], fields, timezone=timezone))
    holding = fields.get("HOLDING_PERIOD", "").strip()
    unit = fields.get("HOLDING_UNIT", "").strip().upper()
    maximum_holding = None
    if holding or unit:
        if not holding or unit not in SUPPORTED_HOLDING_UNITS:
            raise TradeCompletionRejected("HOLDING_PERIOD_REJECTED")
        maximum_holding = f"{holding}:{unit}"
        rules.append(
            _holding_rule(
                holding,
                unit,
                received_at=holding_start or received_at,
                timezone=timezone,
            )
        )
    if "CLOSE_BY_DATE" in fields:
        rules.append(_close_by_rule(fields, timezone=timezone))
    if "CONDITIONAL_CLOSE_DATE" in fields:
        rules.append(
            TimeRule(
                kind=TimeRuleKind.CLOSE_AT_SESSION_END,
                instant=None,
                session_date=fields["CONDITIONAL_CLOSE_DATE"].strip(),
                condition="POSITION_STILL_OPEN",
                provenance=FieldProvenance.OPERATOR_SUPPLIED,
            )
        )
        session_close_instant(fields["CONDITIONAL_CLOSE_DATE"].strip())
    if "ENTRY_EXPIRES" in fields:
        instant = _parse_instant(fields["ENTRY_EXPIRES"], timezone=timezone)
        rules.append(
            TimeRule(
                kind=TimeRuleKind.CANCEL_UNFILLED_ENTRY_AFTER,
                instant=instant,
                session_date=None,
                condition=None,
                provenance=FieldProvenance.OPERATOR_SUPPLIED,
            )
        )
    entry_condition = fields.get("ENTRY_CONDITION", "").strip()
    if entry_condition and entry_condition not in SUPPORTED_CONDITIONS:
        unresolved.append("ENTRY_CONDITION_UNSUPPORTED")
    kinds = [rule.kind for rule in rules]
    if len(kinds) != len(set(kinds)):
        raise TradeCompletionRejected("CONTRADICTORY_TIME_RULES")
    quantities = tuple(
        fields[key]
        for key in ("TARGET_1_QTY", "TARGET_2_QTY", "TARGET_3_QTY")
        if key in fields
    )
    blocked = bool(unresolved) or stored_trigger == "CLOSE"
    return ConditionalCollection(
        stop_trigger_type=stored_trigger,
        time_rules=tuple(rules),
        maximum_holding_period=maximum_holding,
        unresolved_rules=tuple(unresolved),
        entry_condition=entry_condition,
        timezone=timezone,
        target_quantities=quantities,
        executable_blocked=blocked,
    )


def _parse_time_rule(raw: str, *, timezone: str) -> TimeRule:
    parts = [item.strip() for item in raw.split("|")]
    if not parts or parts[0] not in {item.value for item in TimeRuleKind}:
        raise TradeCompletionRejected("UNAPPROVED_CONDITIONAL_EXIT")
    kind = TimeRuleKind(parts[0])
    instant = None
    session_date = None
    condition = None
    if kind is TimeRuleKind.CLOSE_AT_SESSION_END:
        if len(parts) < 2:
            raise TradeCompletionRejected("INVALID_MARKET_DATE")
        session_date = parts[1]
        session_close_instant(session_date)
    elif kind is TimeRuleKind.EVALUATE_CONDITION_AT:
        raise TradeCompletionRejected("CONDITION_REQUIRED")
    else:
        if len(parts) < 2:
            raise TradeCompletionRejected("TIME_RULE_INSTANT_REQUIRED")
        instant = _parse_instant(parts[1], timezone=timezone)
        if len(parts) > 2:
            condition = parts[2]
            if condition not in SUPPORTED_CONDITIONS:
                raise TradeCompletionRejected("UNAPPROVED_CONDITIONAL_EXIT")
    return TimeRule(
        kind=kind,
        instant=instant,
        session_date=session_date,
        condition=condition,
        provenance=FieldProvenance.OPERATOR_SUPPLIED,
    )


def _parse_condition(raw: str, fields: dict[str, str], *, timezone: str) -> TimeRule:
    token = raw.strip()
    if token not in SUPPORTED_CONDITIONS:
        raise TradeCompletionRejected("UNAPPROVED_CONDITIONAL_EXIT")
    deadline = fields.get("CLOSE_BY_DATE") or fields.get("VALID_UNTIL")
    if not deadline:
        raise TradeCompletionRejected("CONDITION_REQUIRED")
    if "T" in deadline or " " in deadline:
        instant = _parse_instant(deadline, timezone=timezone)
    else:
        instant = session_close_instant(deadline)
    return TimeRule(
        kind=TimeRuleKind.EVALUATE_CONDITION_AT,
        instant=instant,
        session_date=None,
        condition=token,
        provenance=FieldProvenance.OPERATOR_SUPPLIED,
    )


def _holding_rule(
    holding: str,
    unit: str,
    *,
    received_at: datetime,
    timezone: str,
) -> TimeRule:
    try:
        count = int(holding)
    except ValueError as error:
        raise TradeCompletionRejected("HOLDING_PERIOD_REJECTED") from error
    if count < 1:
        raise TradeCompletionRejected("HOLDING_PERIOD_REJECTED")
    start = received_at.astimezone(ZoneInfo(timezone)).date()
    if unit == "CALENDAR_DAY":
        close_day = _session_on_or_after(start + timedelta(days=count))
    else:
        close_day = _add_trading_sessions(start, count)
    instant = session_close_instant(close_day.isoformat())
    return TimeRule(
        kind=TimeRuleKind.EXIT_AFTER_MAX_HOLDING,
        instant=instant,
        session_date=close_day.isoformat(),
        condition=None,
        provenance=FieldProvenance.OPERATOR_SUPPLIED,
    )


def _close_by_rule(fields: dict[str, str], *, timezone: str) -> TimeRule:
    day = fields["CLOSE_BY_DATE"].strip()
    clock = fields.get("CLOSE_BY_TIME", "").strip()
    if clock:
        instant = _parse_instant(f"{day}T{clock}", timezone=timezone)
        return TimeRule(
            kind=TimeRuleKind.CLOSE_BY_INSTANT,
            instant=instant,
            session_date=day,
            condition=None,
            provenance=FieldProvenance.OPERATOR_SUPPLIED,
        )
    session_close_instant(day)
    return TimeRule(
        kind=TimeRuleKind.CLOSE_AT_SESSION_END,
        instant=None,
        session_date=day,
        condition=None,
        provenance=FieldProvenance.OPERATOR_SUPPLIED,
    )


def _parse_instant(raw: str, *, timezone: str) -> datetime:
    text = raw.strip()
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as error:
        raise TradeCompletionRejected("NAIVE_TIMESTAMP_REJECTED") from error
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo(timezone))
    return require_trading_instant(parsed)


def _add_trading_sessions(start: date, count: int) -> date:
    day = start
    remaining = count
    while remaining:
        day = day + timedelta(days=1)
        if _is_trading_day(day):
            remaining -= 1
    return day


def _session_on_or_after(day: date) -> date:
    current = day
    while not _is_trading_day(current):
        current = current + timedelta(days=1)
    return current


def _is_trading_day(day: date) -> bool:
    noon = datetime.combine(day, time(12, 0), tzinfo=EASTERN)
    return day.weekday() < 5 and not is_holiday(noon)
