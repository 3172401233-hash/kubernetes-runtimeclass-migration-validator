"""Command line entry point: ``python -m kata_migration <scenario>``.

The CLI is a pure offline reporter: it reads a JSON snapshot, runs the
validator and prints a text report (or JSON). It never invokes kubectl or
contacts the Kubernetes API.
"""

import argparse
import sys
from typing import List, Optional

from .report import render_text
from .scenario import load_scenario
from .models import ScenarioError
from .validator import validate_scenario


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m kata_migration",
        description=(
            "Offline runc -> Kata RuntimeClass migration validator. "
            "Reads a JSON snapshot (RuntimeClass handlers, node features, "
            "pod templates, volumes, scheduling and events) and reports "
            "available nodes, migration phases, erroneous schedules, "
            "blocked pods and a recovery order. Does NOT connect to Kubernetes."
        ),
    )
    parser.add_argument(
        "scenario",
        help="Path to a scenario JSON file or a directory with section JSON files",
    )
    parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="Output format for stdout (default: text)",
    )
    parser.add_argument(
        "--json",
        dest="json_output",
        default=None,
        help="Also write the full machine-readable report to the given JSON path",
    )
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        scenario = load_scenario(args.scenario)
        report = validate_scenario(scenario)
    except ScenarioError as exc:
        print("校验器输入错误: %s" % exc, file=sys.stderr)
        return 2
    except FileNotFoundError as exc:
        print("文件不存在: %s" % exc, file=sys.stderr)
        return 2

    if args.json_output:
        try:
            with open(args.json_output, "w", encoding="utf-8") as handle:
                handle.write(report.to_json())
                handle.write("\n")
        except OSError as exc:
            print("无法写入 JSON 报告 %s: %s" % (args.json_output, exc),
                  file=sys.stderr)
            return 2

    if args.format == "json":
        sys.stdout.write(report.to_json())
        sys.stdout.write("\n")
    else:
        sys.stdout.write(render_text(report))
        sys.stdout.write("\n")
        if args.json_output:
            print("\n完整 JSON 报告已写入: %s" % args.json_output, file=sys.stderr)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
