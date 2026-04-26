"""A small in-process AUMP runtime for applications and examples."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from aump.bridges import AUMP_META_HASH, AUMP_META_ID, AUMP_META_VERSION
from aump.policy import evaluate_action, mandate_hash, validate_evidence_event


@dataclass
class EvidenceLog:
    """Append-only evidence log."""

    events: list[dict[str, Any]] = field(default_factory=list)

    def append(self, event: dict[str, Any]) -> dict[str, Any]:
        """Append a canonical evidence event."""
        self.events.append(event)
        return event


@dataclass
class AumpRuntime:
    """Reference AUMP runtime for resolving and evaluating mandates."""

    mandates: dict[str, dict[str, Any]]
    now: datetime
    evidence: EvidenceLog = field(default_factory=EvidenceLog)

    def resolve_mandate(self, mandate_id: str) -> dict[str, Any]:
        mandate = self.mandates[mandate_id]
        return {
            "id": mandate["id"],
            "hash": mandate_hash(mandate),
            "version": mandate["aump"]["version"],
            "public_summary": mandate.get("disclosure", {}).get("public_summary"),
        }

    def evaluate_action(
        self,
        mandate_id: str,
        action: dict[str, Any],
        *,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return evaluate_action(
            self.mandates[mandate_id],
            action,
            now=self.now,
            context=context,
        )

    def append_evidence(
        self,
        mandate_id: str,
        event_type: str,
        summary: str,
        result: str,
        refs: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Append an evidence event."""
        mandate = self.mandates[mandate_id]
        sequence = len(self.evidence.events) + 1
        refs = refs or {}
        event = {
            "aump": {
                "version": mandate.get("aump", {}).get("version", "0.1.0"),
                "type": "evidence_event",
            },
            "id": f"aump_ev_{sequence:06d}",
            "mandate_ref": {
                "id": mandate_id,
                "hash": mandate_hash(mandate),
                "version": mandate.get("aump", {}).get("version", "0.1.0"),
            },
            "sequence": sequence,
            "created_at": self.now.isoformat().replace("+00:00", "Z"),
            "event_type": event_type,
            "summary": summary,
            "result": result,
            "actor": {
                "role": "runtime",
                "id": mandate.get("agent", {}).get("id", "aump-runtime"),
            },
            "reason_codes": _string_list(refs.get("reason_codes")),
            "downstream_refs": _downstream_refs(refs),
            "privacy": _privacy_for_mandate(mandate),
            "metadata": _metadata(refs),
        }
        valid, reason_codes, _ = validate_evidence_event(
            mandate,
            event,
            now=self.now,
        )
        if not valid:
            raise ValueError(
                "invalid evidence event for mandate policy: "
                + ", ".join(reason_codes),
            )
        return self.evidence.append(event)

    def mcp_tool_call(
        self,
        *,
        tool_name: str,
        mandate_id: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        mandate = self.mandates[mandate_id]
        return {
            "jsonrpc": "2.0",
            "id": f"call_{len(self.evidence.events) + 1}",
            "method": "tools/call",
            "params": {
                "name": tool_name,
                "_meta": {
                    AUMP_META_ID: mandate_id,
                    AUMP_META_HASH: mandate_hash(mandate),
                    AUMP_META_VERSION: mandate.get("aump", {}).get("version", "0.1.0"),
                },
                "arguments": {
                    **arguments,
                },
            },
        }


def _privacy_for_mandate(mandate: dict[str, Any]) -> dict[str, Any]:
    retention = mandate.get("evidence", {}).get("retention", "summary_only")
    redaction = {
        "none": "none",
        "summary_only": "summary",
        "hashes": "hash",
        "full_transcript": "field_redacted",
    }.get(retention, "summary")
    return {
        "retention": retention,
        "contains_private_fields": False,
        "redaction": redaction,
    }


def _downstream_refs(refs: dict[str, Any]) -> list[dict[str, str]]:
    downstream = []
    if isinstance(refs.get("downstream_refs"), list):
        downstream.extend(
            item
            for item in refs["downstream_refs"]
            if isinstance(item, dict) and item.get("protocol") and item.get("id")
        )
    if refs.get("mcp_call_id"):
        downstream.append({"protocol": "mcp", "id": str(refs["mcp_call_id"])})
    if refs.get("checkout_id"):
        downstream.append({"protocol": "ucp", "id": str(refs["checkout_id"])})
    if refs.get("listing_id"):
        downstream.append({"protocol": "marketplace", "id": str(refs["listing_id"])})
    return downstream


def _metadata(refs: dict[str, Any]) -> dict[str, Any]:
    excluded = {"reason_codes", "downstream_refs", "mcp_call_id", "checkout_id"}
    return {
        key: value
        for key, value in refs.items()
        if key not in excluded and isinstance(value, str | int | float | bool)
    }


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str)]
