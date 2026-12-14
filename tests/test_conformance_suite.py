"""Run every conformance manifest case against this SDK.

The conformance fixtures are the single source of expected behavior.
"""

from pathlib import Path
from typing import Any

import pytest

from aump.bridges import validate_bridge
from aump.jsonio import load_json
from aump.policy import (
    evaluate_action,
    parse_datetime,
    validate_evidence_event,
    validate_mandate_semantics,
)
from aump.schemas import SchemaRegistry

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKSPACE_FIXTURES = REPO_ROOT.parent / "conformance" / "fixtures"
SNAPSHOT_FIXTURES = REPO_ROOT / "tests" / "fixtures" / "conformance"
FIXTURES = (
    WORKSPACE_FIXTURES
    if (WORKSPACE_FIXTURES / "manifest.json").exists()
    else SNAPSHOT_FIXTURES
)
MANIFEST = load_json(FIXTURES / "manifest.json")
NOW = parse_datetime(MANIFEST["defaults"]["now"])
SCHEMAS = SchemaRegistry.bundled()


def _actual(case: dict[str, Any]) -> tuple[str, list[str]]:
    category = case["category"]
    if category == "schema":
        payload = load_json(FIXTURES / case["path"])
        errors = SCHEMAS.validate(case["schema"], payload)
        return ("invalid" if errors else "valid"), []
    if category == "bridge":
        valid, _ = validate_bridge(
            load_json(FIXTURES / case["path"]), case["bridge_type"]
        )
        return ("valid" if valid else "invalid"), []

    mandate = load_json(FIXTURES / case.get("mandate", case.get("path")))
    if SCHEMAS.validate("mandate", mandate):
        return ("denied" if category == "action" else "invalid"), ["schema_invalid"]
    if category == "mandate":
        valid, reasons, _ = validate_mandate_semantics(mandate, now=NOW)
        return ("valid" if valid else "invalid"), reasons
    if category == "evidence":
        valid, reasons, _ = validate_evidence_event(
            mandate, load_json(FIXTURES / case["path"]), now=NOW
        )
        return ("valid" if valid else "invalid"), reasons

    action = load_json(FIXTURES / case["action"])
    context = case.get("context", {})
    request = {
        "aump": {"version": "0.1.0", "type": "action_evaluation_request"},
        "mandate_ref": {"id": mandate["id"], "version": "0.1.0"},
        "proposed_action": action,
        "context": context,
    }
    assert SCHEMAS.validate("action-evaluation", request) == []
    response = evaluate_action(mandate, action, now=NOW, context=context)
    assert SCHEMAS.validate("action-evaluation", response) == []
    return response["decision"], response["reason_codes"]


@pytest.mark.parametrize("case", MANIFEST["cases"], ids=lambda case: case["id"])
def test_conformance_case(case: dict[str, Any]) -> None:
    expected = (case["expect"], sorted(case.get("reason_codes", [])))
    decision, reasons = _actual(case)
    if case["category"] in {"schema", "bridge"}:
        assert decision == case["expect"]
    else:
        assert (decision, sorted(reasons)) == expected
