"""Argument definitions shared by the live runners and dependency-free help."""

from __future__ import annotations

import argparse
from pathlib import Path
from uuid import UUID

DEFAULT_EVIDENCE = Path(".generated") / "runs"
# The four processes of 01's 7.8: entry point and health address. They are MCB-3's.
PROCESSES = {
    "api": ("mission_control.bootstrap.api_process", "MC_API_BIND"),
    "scheduler": ("mission_control.bootstrap.scheduler_process", "MC_SCHEDULER_HEALTH_BIND"),
    "work": ("mission_control.bootstrap.work_process", "MC_WORK_HEALTH_BIND"),
    "ingress": ("mission_control.bootstrap.ingress_process", "MC_INGRESS_BIND"),
}
EXIT_SERVICE = "exit"


def stack_parser(description: str | None = None) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="./dev", description=description, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="verb", required=True)
    raw = argparse.RawDescriptionHelpFormatter
    p_up = sub.add_parser(
        "up", help="start the local stack, run the installer, start the four processes",
        description="Examples:\n  ./dev up\n"
        "  ./dev up --seed tests/tables/compiler/fixtures/seed_f0   (the scripted model, $0)",
        formatter_class=raw,
    )  # fmt: skip
    p_up.add_argument("--fresh", action="store_true", help="remove the volumes and the files first")
    p_up.add_argument(
        "--database",
        metavar="TARGET",
        help="the PostgreSQL to use, kept in local.env until changed: `stack` (this stack's own,"
        " the default) or a named postgres plane (remote also requires --yes-remote)."
        " Startup runs the installer. Verify ownership and exact releases first."
        " Never point this stack at the canonical AI Engineer database.",
    )
    p_up.add_argument(
        "--yes-remote", action="store_true", help="allow a remote --database, with the owner's go"
    )
    p_up.add_argument(
        "--seed",
        type=Path,
        metavar="DIR",
        help="start api and work on this seed folder (MC_SEED_DIR), e.g."
        " tests/tables/compiler/fixtures/seed_f0 for the scripted model",
    )
    sub.add_parser(
        "down", help="stop the local stack; the volumes stay",
        description="Example: ./dev down   (./dev up starts it again with its data)",
    )  # fmt: skip
    p_restart = sub.add_parser(
        "restart", help="start one process again",
        description="Examples:\n  ./dev restart work\n"
        "  ./dev restart api --set MC_SEED_DIR=tests/tables/compiler/fixtures/seed_f0\n"
        "Without --set MC_SEED_DIR the process reads the release's shipped seed, unless the"
        " shell sets MC_SEED_DIR.",
        formatter_class=raw,
    )  # fmt: skip
    p_restart.add_argument("process", choices=sorted([*PROCESSES, EXIT_SERVICE]))
    p_restart.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    p_agent = sub.add_parser(
        "agent", help="mint an agent's credential and missionctl profile", formatter_class=raw,
        description="Example: ./dev agent coordinator   then  ./dev record RUN_ID --profile"
        " belllabs-local-coordinator, or its token as the bearer token of POST /mcp",
    )  # fmt: skip
    p_agent.add_argument("name", help="the agent's name, such as coordinator")
    p_agent.add_argument("--operation", action="append", default=[])
    p_agent.add_argument(
        "--tool-profile", help="composer, watcher or operator: the agent's MCP tools (U18)"
    )
    p_agent.add_argument("--catalog-item", action="append", default=[])
    p_publisher = sub.add_parser("publisher", help="mint a scoped fixture publisher")
    p_publisher.add_argument("name")
    p_publisher.add_argument("--catalog-item", action="append", required=True)
    sub.add_parser("versions", help="the stack's versions as JSON, for ./dev accept")
    sub.add_parser("claim", help="take the claim for a walk, waiting while another holds it")
    p_give_back = sub.add_parser("give-back", help="give back this session's claim")
    p_give_back.add_argument("--text", help="the claim's whole text, as `claim` printed it")
    return parser


def run_parser(description: str | None = None) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="./dev", description=description, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="verb", required=True)
    p_send = sub.add_parser(
        "send",
        help="check, submit, approve as the owner and start one workflow run",
        description="Submits, approves as owner and starts by default. Never use for preview.\n"
        "Example (scripted, $0, after ./dev up --seed"
        " tests/tables/compiler/fixtures/seed_f0):\n  ./dev send"
        ' tests/tables/compiler/fixtures/manifests/f0.yaml --input topic="agent SDKs"',
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_send.add_argument("manifest", type=Path, help="the manifest file (YAML)")
    p_send.add_argument(
        "--input",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="one workflow input; VALUE is JSON when it parses as JSON",
    )
    p_send.add_argument("--inputs-file", type=Path, help="the inputs as one JSON object")
    p_send.add_argument(
        "--no-approve",
        action="store_true",
        help="submit for approval without approving or starting (still writes)",
    )
    p_watch = sub.add_parser(
        "watch",
        help="follow a run to its end: one JSON line per change",
        description="Example: ./dev watch 72b0e6e3-079b-5361-941b-2bcde7540aeb --timeout 120",
    )
    p_watch.add_argument("run_id", type=UUID)
    p_watch.add_argument("--timeout", type=float, default=300.0, help="seconds (default 300)")
    p_watch.add_argument("--interval", type=float, default=1.0, help="seconds between reads")
    p_watch.add_argument(
        "--transcript", type=Path, help="refresh this Markdown file during the run and at its end"
    )
    p_record = sub.add_parser(
        "record",
        help="a run's record entries, paged: kind, address, state, body hash",
        description="Examples:\n  ./dev record RUN_ID\n"
        "  ./dev record RUN_ID --kind output_submitted",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_record.add_argument("run_id", type=UUID)
    p_record.add_argument("--kind", action="append", default=[], help="only entries of KIND")
    p_record.add_argument("--address", help="only entries whose address starts with this")
    p_record.add_argument("--limit", type=int, help="at most N entries")
    p_evidence = sub.add_parser(
        "evidence",
        help="a run's outputs reopened by hash, its transcript and a receipt",
        description="Examples:\n  ./dev evidence RUN_ID\n  ./dev evidence RUN_ID --out DIR"
        ' --receipt paid.json --objective "what it proves"\n  ./dev evidence --check DIR',
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_evidence.add_argument("run_id", type=UUID, nargs="?")
    p_evidence.add_argument(
        "--workspace", action="store_true", help="also reopen and verify captured workspace files"
    )
    p_evidence.add_argument(
        "--out", type=Path, help=f"default {DEFAULT_EVIDENCE.as_posix()}/RUN_ID"
    )
    p_evidence.add_argument(
        "--objective",
        default="What this run proves: not stated.",
        help="one sentence: what the run proves",
    )
    p_evidence.add_argument(
        "--receipt", type=Path, help="a priced receipt (paid F1 format), for the reconciled cost"
    )
    p_evidence.add_argument(
        "--check",
        type=Path,
        metavar="DIR",
        help="re-hash a written folder against its receipt; no stack needed",
    )
    for sub_parser in (p_send, p_watch, p_record, p_evidence):
        sub_parser.add_argument("--profile", help="the installation whose profile to use")
    return parser
