"""Command-line interface for KubeRehearse."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from kuberehearse.daytona import DaytonaAdapter, DaytonaError
from kuberehearse.runner import RehearsalError, RehearsalRunner
from kuberehearse.scenario import ScenarioError, load_scenario


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kuberehearse",
        description="Rehearse Kubernetes upgrades and retain deterministic evidence.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    run_parser = subparsers.add_parser("run", help="run one rehearsal scenario")
    run_parser.add_argument("scenario", type=Path, help="path to a scenario YAML file")
    run_parser.add_argument(
        "--workdir",
        type=Path,
        default=Path.cwd(),
        help="repository working directory (default: current directory)",
    )
    run_parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path(".rehearsals"),
        help="evidence directory (default: .rehearsals)",
    )
    daytona_parser = subparsers.add_parser(
        "daytona",
        help="run one scenario inside a managed Daytona sandbox",
    )
    daytona_parser.add_argument("scenario", type=Path, help="scenario YAML file")
    daytona_parser.add_argument("--sandbox", default="kuberehearse")
    daytona_parser.add_argument("--region", default="eu")
    daytona_parser.add_argument("--cpu", type=int, default=2)
    daytona_parser.add_argument("--memory", type=int, default=4, help="memory in GiB")
    daytona_parser.add_argument("--disk", type=int, default=10, help="disk in GiB")
    daytona_parser.add_argument("--auto-stop", type=int, default=60)
    daytona_parser.add_argument(
        "--dockerfile",
        type=Path,
        default=Path("Dockerfile.daytona"),
    )
    daytona_parser.add_argument("--workdir", type=Path, default=Path.cwd())
    daytona_parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path(".rehearsals/daytona"),
    )
    daytona_parser.add_argument(
        "--no-sync",
        action="store_true",
        help="use the repository already present in the sandbox",
    )
    cleanup = daytona_parser.add_mutually_exclusive_group()
    cleanup.add_argument(
        "--stop",
        action="store_true",
        help="stop the sandbox after retrieving evidence",
    )
    cleanup.add_argument(
        "--delete",
        action="store_true",
        help="delete the sandbox after retrieving evidence",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        scenario_path = args.scenario.resolve()
        scenario = load_scenario(scenario_path)
        if args.command == "run":
            runner = RehearsalRunner(
                scenario=scenario,
                scenario_path=scenario_path,
                workdir=args.workdir,
                output_root=args.output_dir,
            )
            runner.run()
        elif args.command == "daytona":
            cleanup = "delete" if args.delete else "stop" if args.stop else None
            adapter = DaytonaAdapter(
                scenario=scenario,
                scenario_path=scenario_path,
                workdir=args.workdir,
                output_root=args.output_dir,
                sandbox=args.sandbox,
                region=args.region,
                cpu=args.cpu,
                memory=args.memory,
                disk=args.disk,
                auto_stop=args.auto_stop,
                dockerfile=args.dockerfile,
                sync=not args.no_sync,
                cleanup=cleanup,
            )
            adapter.run()
        else:
            return 2
    except (ScenarioError, RehearsalError, DaytonaError) as error:
        print(f"kuberehearse: {error}", file=sys.stderr)
        return 1
    return 0
