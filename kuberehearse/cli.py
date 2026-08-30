"""Command-line interface for KubeRehearse."""

from __future__ import annotations

import argparse
import sys
import threading
import webbrowser
from pathlib import Path

from kuberehearse.daytona import DaytonaAdapter, DaytonaError
from kuberehearse.fleet import DemoAlreadyRunning, DemoFleet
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
    demo_parser = subparsers.add_parser(
        "demo",
        help="launch the Daytona judge demo and visual control room",
    )
    demo_parser.add_argument("--host", default="127.0.0.1")
    demo_parser.add_argument("--port", type=int, default=8765)
    demo_parser.add_argument("--region", default="eu")
    demo_parser.add_argument("--cpu", type=int, default=2)
    demo_parser.add_argument("--memory", type=int, default=3, help="memory in GiB")
    demo_parser.add_argument("--disk", type=int, default=10, help="disk in GiB")
    demo_parser.add_argument("--auto-stop", type=int, default=60)
    demo_parser.add_argument(
        "--dockerfile",
        type=Path,
        default=Path("Dockerfile.daytona"),
    )
    demo_parser.add_argument("--workdir", type=Path, default=Path.cwd())
    demo_parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path(".rehearsals/fleet"),
    )
    demo_parser.add_argument(
        "--no-sync",
        action="store_true",
        help="use repositories already present in the sandboxes",
    )
    demo_parser.add_argument(
        "--full",
        action="store_true",
        help="run the preserved three-universe fleet instead of the two-universe judge flow",
    )
    demo_parser.add_argument(
        "--manual-start",
        action="store_true",
        help="show the control room without automatically launching the fleet",
    )
    demo_parser.add_argument(
        "--no-open",
        action="store_true",
        help="do not open the control room in the default browser",
    )
    demo_cleanup = demo_parser.add_mutually_exclusive_group()
    demo_cleanup.add_argument(
        "--stop",
        action="store_true",
        help="stop the sandboxes after evidence retrieval",
    )
    demo_cleanup.add_argument(
        "--delete",
        action="store_true",
        help="delete the sandboxes after evidence retrieval",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "run":
            scenario_path = args.scenario.resolve()
            scenario = load_scenario(scenario_path)
            runner = RehearsalRunner(
                scenario=scenario,
                scenario_path=scenario_path,
                workdir=args.workdir,
                output_root=args.output_dir,
            )
            runner.run()
        elif args.command == "daytona":
            scenario_path = args.scenario.resolve()
            scenario = load_scenario(scenario_path)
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
        elif args.command == "demo":
            import uvicorn

            from kuberehearse.web import create_app

            if not 1 <= args.port <= 65535:
                raise DaytonaError("--port must be between 1 and 65535")
            cleanup = "delete" if args.delete else "stop" if args.stop else None
            fleet = DemoFleet(
                workdir=args.workdir,
                output_root=args.output_dir,
                region=args.region,
                cpu=args.cpu,
                memory=args.memory,
                disk=args.disk,
                auto_stop=args.auto_stop,
                dockerfile=args.dockerfile,
                sync=not args.no_sync,
                cleanup=cleanup,
                universes=None if args.full else ("control", "proposed"),
            )
            remediation = None
            if not args.full:
                remediation = DemoFleet(
                    workdir=args.workdir,
                    output_root=args.output_dir / "optional-remediation",
                    region=args.region,
                    cpu=args.cpu,
                    memory=args.memory,
                    disk=args.disk,
                    auto_stop=args.auto_stop,
                    dockerfile=args.dockerfile,
                    sync=not args.no_sync,
                    cleanup=cleanup,
                    universes=("remediated",),
                )
            control_room = create_app(
                fleet,
                remediation_fleet=remediation,
                full_mode=args.full,
            )
            url = f"http://{args.host}:{args.port}"
            print(f"KubeRehearse Control Room: {url}", flush=True)
            if not args.manual_start:
                fleet.start()
            if not args.no_open:
                threading.Timer(0.8, lambda: webbrowser.open(url)).start()
            uvicorn.run(control_room, host=args.host, port=args.port, log_level="warning")
        else:
            return 2
    except (ScenarioError, RehearsalError, DaytonaError, DemoAlreadyRunning) as error:
        print(f"kuberehearse: {error}", file=sys.stderr)
        return 1
    return 0
