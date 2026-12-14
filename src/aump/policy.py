"""AUMP v0.1 policy evaluation."""

from __future__ import annotations

import calendar
import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any

COMMITMENT_ACTIONS = {
    "accept_deal",
    "complete_checkout",
    "create_ap2_checkout_mandate",
    "place_order",
    "create_ap2_payment_mandate",
}

_INTERVAL_DAYS = {"daily": 1, "weekly": 7, "biweekly": 14}
_INTERVAL_MONTHS = {"monthly": 1, "quarterly": 3, "annually": 12}


def parse_datetime(value: str) -> datetime:
    """Parse an RFC 3339-ish datetime."""
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def validate_mandate_semantics(
    mandate: dict[str, Any],
    *,
    now: datetime,
) -> tuple[bool, list[str], list[str]]:
    """Validate mandate requirements that are semantic, not just structural."""
    reason_codes: list[str] = []
    paths: list[str] = []

    if mandate.get("status") != "active":
        reason_codes.append("mandate_inactive")
        paths.append("$.status")

    expires_at = mandate.get("expires_at")
    if isinstance(expires_at, str):
        try:
            if parse_datetime(expires_at) <= now:
                reason_codes.append("mandate_expired")
                paths.append("$.expires_at")
        except ValueError:
            reason_codes.append("schema_invalid")
            paths.append("$.expires_at")

    if (
        mandate.get("authority", {}).get("mode") == "delegated"
        and not _has_objective_bound(mandate)
    ):
        reason_codes.append("scope_violation")
        paths.append("$.authority")

    return not reason_codes, reason_codes, paths


def mandate_hash(mandate: dict[str, Any]) -> str:
    """Return a deterministic hash for a mandate payload."""
    encoded = json.dumps(mandate, sort_keys=True, separators=(",", ":")).encode()
    return f"sha256-{sha256(encoded).hexdigest()}"


def validate_evidence_event(
    mandate: dict[str, Any],
    event: dict[str, Any],
    *,
    now: datetime,
) -> tuple[bool, list[str], list[str]]:
    """Validate evidence event semantics against a mandate."""
    reason_codes: list[str] = []
    paths: list[str] = []

    mandate_ok, mandate_reasons, mandate_paths = validate_mandate_semantics(
        mandate,
        now=now,
    )
    if not mandate_ok:
        reason_codes.extend(mandate_reasons)
        paths.extend(mandate_paths)

    mandate_ref = event.get("mandate_ref", {})
    mandate_id_matches = mandate_ref.get("id") == mandate.get("id")
    if not mandate_id_matches:
        reason_codes.append("evidence_mandate_mismatch")
        paths.append("$.mandate_ref.id")
    if mandate_id_matches and mandate_ref.get("hash") != mandate_hash(mandate):
        reason_codes.append("evidence_mandate_hash_mismatch")
        paths.append("$.mandate_ref.hash")

    evidence_policy = mandate.get("evidence", {})
    required_events = set(evidence_policy.get("events_required", []))
    if required_events and event.get("event_type") not in required_events:
        reason_codes.append("evidence_event_type_not_required")
        paths.append("$.event_type")

    retention = evidence_policy.get("retention")
    privacy = event.get("privacy", {})
    if retention and privacy.get("retention") != retention:
        reason_codes.append("evidence_retention_mismatch")
        paths.append("$.privacy.retention")
    if retention != "full_transcript" and privacy.get("contains_private_fields"):
        reason_codes.append("evidence_private_field_leak")
        paths.append("$.privacy.contains_private_fields")

    return not reason_codes, _stable_unique(reason_codes), _stable_unique(paths)


def evaluate_action(
    mandate: dict[str, Any],
    action: dict[str, Any],
    *,
    now: datetime,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate a proposed action against a mandate."""
    context = context or {}
    denied_reasons: list[str] = []
    denied_paths: list[str] = []
    escalation_reasons: list[str] = []
    escalation_paths: list[str] = []

    mandate_ok, mandate_reasons, mandate_paths = validate_mandate_semantics(
        mandate,
        now=now,
    )
    if not mandate_ok:
        denied_reasons.extend(mandate_reasons)
        denied_paths.extend(mandate_paths)

    authority = mandate.get("authority", {})
    action_type = action.get("type")
    permissions = set(authority.get("permissions", []))
    if action_type not in permissions:
        denied_reasons.append("scope_violation")
        denied_paths.append("$.authority.permissions")

    prohibited_actions = set(authority.get("prohibited_actions", []))
    if action_type in prohibited_actions:
        denied_reasons.append("scope_violation")
        denied_paths.append("$.authority.prohibited_actions")

    if (
        action_type == "accept_deal"
        and "accept_deal_without_approval" in prohibited_actions
        and not context.get("approval")
    ):
        escalation_reasons.append("escalation_required")
        escalation_paths.append("$.authority.prohibited_actions")

    _evaluate_amount(
        mandate=mandate,
        action=action,
        context=context,
        now=now,
        denied_reasons=denied_reasons,
        denied_paths=denied_paths,
    )
    _evaluate_disclosures(mandate, action, context, denied_reasons, denied_paths)
    _evaluate_escalation(
        mandate,
        action,
        context,
        escalation_reasons,
        escalation_paths,
    )

    if denied_reasons:
        decision = "denied"
        reason_codes = _stable_unique(denied_reasons)
        paths = _stable_unique(denied_paths)
    elif escalation_reasons:
        decision = "requires_escalation"
        reason_codes = _stable_unique(escalation_reasons)
        paths = _stable_unique(escalation_paths)
    else:
        decision = "allowed"
        reason_codes = []
        paths = []

    return {
        "aump": {
            "version": mandate.get("aump", {}).get("version", "0.1.0"),
            "type": "action_evaluation_response",
        },
        "mandate_ref": {
            "id": mandate.get("id", ""),
            "version": mandate.get("aump", {}).get("version", "0.1.0"),
        },
        "decision": decision,
        "reason_codes": reason_codes,
        "paths": paths,
        "summary": _summary(decision, reason_codes),
    }


def _has_objective_bound(mandate: dict[str, Any]) -> bool:
    authority = mandate.get("authority", {})
    purpose = mandate.get("purpose", {})
    return any(
        [
            "budget" in authority,
            bool(authority.get("prohibited_actions")),
            bool(purpose.get("allowed_categories")),
            bool(purpose.get("allowed_counterparties")),
            bool(purpose.get("excluded_counterparties")),
        ]
    )


def _evaluate_amount(
    *,
    mandate: dict[str, Any],
    action: dict[str, Any],
    context: dict[str, Any],
    now: datetime,
    denied_reasons: list[str],
    denied_paths: list[str],
) -> None:
    amount = action.get("amount")
    if not isinstance(amount, dict):
        return

    budget = mandate.get("authority", {}).get("budget")
    if not isinstance(budget, dict):
        denied_reasons.append("scope_violation")
        denied_paths.append("$.authority.budget")
        return

    def deny(reason: str, path: str) -> None:
        denied_reasons.extend(["hard_constraint_violation", reason])
        denied_paths.append(path)

    currency = budget.get("currency")
    if amount.get("currency") != currency:
        deny("currency_mismatch", "$.authority.budget.currency")

    # The checked total cannot be lower than its own item and shipping parts.
    total = max(
        _minor(amount.get("total_minor")),
        _minor(amount.get("item_minor")) + _minor(amount.get("shipping_minor")),
    )
    max_total = budget.get("max_total_minor")
    if isinstance(max_total, int) and total > max_total:
        deny("price_above_budget", "$.authority.budget.max_total_minor")

    for part, cap, reason in (
        ("item_minor", "max_item_minor", "item_above_budget"),
        ("shipping_minor", "max_shipping_minor", "shipping_above_budget"),
    ):
        value = amount.get(part)
        limit = budget.get(cap)
        if isinstance(value, int) and isinstance(limit, int) and value > limit:
            deny(reason, f"$.authority.budget.{cap}")

    reset_interval = budget.get("reset_interval")
    if reset_interval is None:
        return
    start = interval_start(
        parse_datetime(mandate["issued_at"]),
        reset_interval,
        now,
    )
    spent = 0
    for index, entry in enumerate(context.get("spending_history", [])):
        if not isinstance(entry, dict):
            continue
        if start is not None and parse_datetime(entry["at"]) < start:
            continue
        if entry.get("currency") != currency:
            deny(
                "currency_mismatch",
                f"$.context.spending_history[{index}].currency",
            )
            continue
        spent += _minor(entry.get("total_minor"))
    if isinstance(max_total, int) and total <= max_total < spent + total:
        deny("interval_budget_exceeded", "$.authority.budget.reset_interval")


def interval_start(
    anchor: datetime,
    reset_interval: str,
    now: datetime,
) -> datetime | None:
    """Return the start of the budget interval containing now.

    None means the interval is the whole mandate lifetime.
    """
    if reset_interval == "never":
        return None
    if now <= anchor:
        return anchor
    if reset_interval in _INTERVAL_DAYS:
        step = timedelta(days=_INTERVAL_DAYS[reset_interval])
        return anchor + ((now - anchor) // step) * step
    step = _INTERVAL_MONTHS[reset_interval]
    months = (now.year - anchor.year) * 12 + now.month - anchor.month
    months -= months % step
    start = _add_months(anchor, months)
    if start > now:
        start = _add_months(anchor, months - step)
    return start


def _add_months(value: datetime, months: int) -> datetime:
    year, month_index = divmod(value.month - 1 + months, 12)
    year += value.year
    day = min(value.day, calendar.monthrange(year, month_index + 1)[1])
    return value.replace(year=year, month=month_index + 1, day=day)


def _minor(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _evaluate_disclosures(
    mandate: dict[str, Any],
    action: dict[str, Any],
    context: dict[str, Any],
    denied_reasons: list[str],
    denied_paths: list[str],
) -> None:
    disclosures = action.get("disclosures", [])
    if not isinstance(disclosures, list) or not disclosures:
        return

    disclosure_policy = mandate.get("disclosure", {})
    default = disclosure_policy.get("default", "deny")
    counterparty = action.get("counterparty")
    conditions = set(context.get("conditions", []))

    def matches(key: str, field: Any) -> bool:
        return any(
            _rule_applies(
                rule,
                field,
                counterparty,
                conditions,
                prohibit=key == "prohibited",
            )
            for rule in disclosure_policy.get(key, [])
            if isinstance(rule, dict)
        )

    for index, disclosure in enumerate(disclosures):
        if not isinstance(disclosure, dict):
            continue
        field = disclosure.get("field")
        should_deny = (
            matches("prohibited", field)
            or _is_protected_field(mandate, field)
            or (default == "deny" and not matches("allowed", field))
        )
        if should_deny:
            denied_reasons.append("disclosure_denied")
            denied_paths.append(f"$.proposed_action.disclosures[{index}].field")


def _rule_applies(
    rule: dict[str, Any],
    field: Any,
    counterparty: Any,
    conditions: set[str],
    *,
    prohibit: bool,
) -> bool:
    """Whether a disclosure rule covers this field, recipient and situation."""
    if rule.get("field") != field:
        return False
    scope = rule.get("counterparty_scope")
    # A scoped prohibition also covers an action that names no recipient.
    if (
        scope not in (None, "", "*")
        and scope != counterparty
        and not (prohibit and not counterparty)
    ):
        return False
    return set(rule.get("required_conditions", [])) <= conditions


def _evaluate_escalation(
    mandate: dict[str, Any],
    action: dict[str, Any],
    context: dict[str, Any],
    escalation_reasons: list[str],
    escalation_paths: list[str],
) -> None:
    escalation = mandate.get("escalation", {})
    required_conditions = set(escalation.get("required_conditions", []))
    active_conditions = set(context.get("conditions", []))
    if required_conditions & active_conditions:
        escalation_reasons.append("escalation_required")
        escalation_paths.append("$.escalation.required_conditions")

    threshold = escalation.get("confidence_threshold")
    confidence = context.get("confidence")
    if (
        isinstance(threshold, int | float)
        and isinstance(confidence, int | float)
        and confidence < threshold
    ):
        escalation_reasons.append("escalation_required")
        escalation_reasons.append("confidence_below_threshold")
        escalation_paths.append("$.escalation.confidence_threshold")

    authority = mandate.get("authority", {})
    is_commitment = (
        bool(action.get("commitment")) or action.get("type") in COMMITMENT_ACTIONS
    )
    if authority.get("mode") == "supervised" and is_commitment:
        escalation_reasons.append("escalation_required")
        escalation_paths.append("$.authority.mode")

    if (
        authority.get("requires_trusted_ui_for_commitment")
        and is_commitment
        and not context.get("trusted_ui_approved")
    ):
        escalation_reasons.append("escalation_required")
        escalation_paths.append("$.authority.requires_trusted_ui_for_commitment")


def _is_protected_field(mandate: dict[str, Any], field: Any) -> bool:
    if not isinstance(field, str):
        return False

    for protected in mandate.get("negotiation", {}).get("protected_fields", []):
        if field == protected or field.endswith(f".{protected}"):
            return True

    return field == "preferences.private_notes" or field.endswith(".private_notes")


def _stable_unique(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            result.append(value)
    return result


def _summary(decision: str, reason_codes: list[str]) -> str:
    if decision == "allowed":
        return "The proposed action is allowed by the active mandate."
    if decision == "requires_escalation":
        return "The proposed action requires trusted review before continuing."
    return "The proposed action is denied by mandate policy: " + ", ".join(
        reason_codes
    )
