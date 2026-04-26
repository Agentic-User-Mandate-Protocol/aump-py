"""A small in-process AUMP runtime for applications and examples."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from hashlib import sha256
from typing import Any

from aump.bridges import AUMP_META_HASH, AUMP_META_ID, AUMP_META_VERSION
from aump.policy import evaluate_action


def mandate_hash(mandate: dict[str, Any]) -> str:
    """Return a deterministic hash for a mandate."""
    encoded = json.dumps(mandate, sort_keys=True, separators=(",", ":")).encode()
    return f"sha256-{sha256(encoded).hexdigest()}"


@dataclass
class EvidenceLog:
    """Append-only evidence log."""

    events: list[dict[str, Any]] = field(default_factory=list)

    def append(
        self,
        *,
        mandate_id: str,
        event_type: str,
        summary: str,
        result: str,
        refs: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        event = {
            "index": len(self.events) + 1,
            "mandate_id": mandate_id,
            "type": event_type,
            "summary": summary,
            "result": result,
            "refs": refs or {},
        }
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
        return self.evidence.append(
            mandate_id=mandate_id,
            event_type=event_type,
            summary=summary,
            result=result,
            refs=refs,
        )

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
