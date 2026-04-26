"""Command-line interface for aump-py."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from aump.bridges import validate_bridge
from aump.jsonio import dump_json, load_json
from aump.policy import evaluate_action, parse_datetime, validate_evidence_event
from aump.schemas import SchemaRegistry


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aump")
    subparsers = parser.add_subparsers(dest="command", required=True)

    validate = subparsers.add_parser("validate")
    validate.add_argument(
        "schema",
        choices=("mandate", "profile", "action-evaluation", "evidence-event"),
    )
    validate.add_argument("path")

    validate_evidence = subparsers.add_parser("validate-evidence")
    validate_evidence.add_argument("--mandate", required=True)
    validate_evidence.add_argument("--event", required=True)
    validate_evidence.add_argument("--now", default="2026-04-25T18:00:00Z")

    validate_bridge_cmd = subparsers.add_parser("validate-bridge")
    validate_bridge_cmd.add_argument(
        "bridge_type",
        choices=(
            "mcp_meta",
            "mcp_tool",
            "a2a_extension",
            "a2a_message",
            "ucp_reference",
        ),
    )
    validate_bridge_cmd.add_argument("path")

    evaluate = subparsers.add_parser("evaluate-action")
    evaluate.add_argument("--mandate", required=True)
    evaluate.add_argument("--action", required=True)
    evaluate.add_argument("--now", default="2026-04-25T18:00:00Z")
    evaluate.add_argument("--context")

    args = parser.parse_args(argv)
    if args.command == "validate":
        registry = SchemaRegistry.bundled()
        errors = registry.validate(args.schema, load_json(Path(args.path)))
        if errors:
            for error in errors:
                sys.stderr.write(error + "\n")
            return 1
        return 0

    if args.command == "validate-evidence":
        valid, reason_codes, paths = validate_evidence_event(
            load_json(Path(args.mandate)),
            load_json(Path(args.event)),
            now=parse_datetime(args.now),
        )
        result = {"valid": valid, "reason_codes": reason_codes, "paths": paths}
        sys.stdout.write(dump_json(result))
        return 0 if valid else 1

    if args.command == "validate-bridge":
        valid, errors = validate_bridge(load_json(Path(args.path)), args.bridge_type)
        result = {"valid": valid, "errors": errors}
        sys.stdout.write(dump_json(result))
        return 0 if valid else 1

    if args.command == "evaluate-action":
        context = load_json(Path(args.context)) if args.context else {}
        result = evaluate_action(
            load_json(Path(args.mandate)),
            load_json(Path(args.action)),
            now=parse_datetime(args.now),
            context=context,
        )
        sys.stdout.write(dump_json(result))
        return 0

    parser.error(f"unknown command {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
