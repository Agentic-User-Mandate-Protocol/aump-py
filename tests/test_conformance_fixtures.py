from pathlib import Path

from aump.bridges import validate_bridge
from aump.jsonio import load_json
from aump.policy import evaluate_action, parse_datetime, validate_mandate_semantics
from aump.schemas import SchemaRegistry

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKSPACE_FIXTURES = REPO_ROOT.parent / "conformance" / "fixtures"
SNAPSHOT_FIXTURES = REPO_ROOT / "tests" / "fixtures" / "conformance"
FIXTURES = (
    WORKSPACE_FIXTURES
    if (WORKSPACE_FIXTURES / "manifest.json").exists()
    else SNAPSHOT_FIXTURES
)


def test_bundled_schemas_validate_conformance_examples() -> None:
    registry = SchemaRegistry.bundled()
    for path in (FIXTURES / "mandates").glob("*.valid.json"):
        assert registry.validate("mandate", load_json(path)) == []
    assert (
        registry.validate(
            "profile",
            load_json(FIXTURES / "profiles" / "aump-profile.valid.json"),
        )
        == []
    )


def test_mandate_lifecycle_matches_conformance() -> None:
    now = parse_datetime("2026-04-25T18:00:00Z")
    valid, reason_codes, _ = validate_mandate_semantics(
        load_json(FIXTURES / "mandates" / "marketplace-buyer.valid.json"),
        now=now,
    )
    assert valid is True
    assert reason_codes == []

    valid, reason_codes, _ = validate_mandate_semantics(
        load_json(FIXTURES / "mandates" / "marketplace-buyer.expired.json"),
        now=now,
    )
    assert valid is False
    assert reason_codes == ["mandate_expired"]


def test_action_decisions_match_core_conformance_cases() -> None:
    now = parse_datetime("2026-04-25T18:00:00Z")
    mandate = load_json(FIXTURES / "mandates" / "marketplace-buyer.valid.json")

    allowed = evaluate_action(
        mandate,
        load_json(FIXTURES / "actions" / "accept-ping-pong.allowed.json"),
        now=now,
    )
    assert allowed["decision"] == "allowed"

    denied = evaluate_action(
        mandate,
        load_json(FIXTURES / "actions" / "accept-over-budget.denied.json"),
        now=now,
    )
    assert denied["decision"] == "denied"
    assert "price_above_budget" in denied["reason_codes"]

    disclosure = evaluate_action(
        mandate,
        load_json(FIXTURES / "actions" / "reveal-reservation.denied.json"),
        now=now,
    )
    assert disclosure["decision"] == "denied"
    assert disclosure["reason_codes"] == ["disclosure_denied"]


def test_bridge_validation_matches_conformance_fixtures() -> None:
    mcp = load_json(FIXTURES / "bridges" / "mcp-evaluate-action-tool-call.valid.json")
    mcp_tool = load_json(FIXTURES / "bridges" / "mcp-evaluate-action-tool.valid.json")
    a2a = load_json(FIXTURES / "bridges" / "a2a-message-mandate-ref.valid.json")
    ucp_invalid = load_json(FIXTURES / "bridges" / "ucp-full-mandate.invalid.json")

    assert validate_bridge(mcp, "mcp_meta") == (True, [])
    assert validate_bridge(mcp_tool, "mcp_tool") == (True, [])
    assert validate_bridge(a2a, "a2a_message") == (True, [])
    assert validate_bridge(ucp_invalid, "ucp_reference")[0] is False
