import argparse
import sys
from pathlib import Path

from .engine import fit_profile, score
from .io import read_json, read_traces, write_model, write_text
from .models import Profile
from .reporting import exit_code, markdown


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="semdrift")
    commands = parser.add_subparsers(dest="command", required=True)
    fit = commands.add_parser("fit")
    fit.add_argument("trace", type=Path)
    fit.add_argument("--output", type=Path, required=True)
    compare = commands.add_parser("score")
    compare.add_argument("trace", type=Path)
    compare.add_argument("--profile", type=Path, required=True)
    compare.add_argument("--output", type=Path, required=True)
    compare.add_argument("--fail-on", choices=("medium", "high"), default="medium",
                         help="Minimum finding severity that exits 1; inconclusive input always exits 2")
    compare.add_argument("--summary", type=Path, help="Write and print a concise Markdown summary")
    args = parser.parse_args(argv)
    try:
        if args.command == "fit":
            if args.output.resolve() == args.trace.resolve():
                raise ValueError("Profile output must not overwrite the input trace")
            profile = fit_profile(read_traces(args.trace))
            write_model(args.output, profile)
            return 0
        inputs = {args.trace.resolve(), args.profile.resolve()}
        outputs = [args.output.resolve()] + ([args.summary.resolve()] if args.summary is not None else [])
        if any(path in inputs for path in outputs) or len(set(outputs)) != len(outputs):
            raise ValueError("Report/summary outputs must be distinct from each other and the inputs")
        profile = Profile.model_validate(read_json(args.profile.read_text()))
        report = score(profile, read_traces(args.trace, profile.config.max_records))
        write_model(args.output, report)
        if args.summary is not None:
            summary = markdown(report, args.fail_on)
            write_text(args.summary, summary)
            print(summary, end="")
        return exit_code(report, args.fail_on)
    except (OSError, ValueError) as error:
        print(f"semdrift: {error}", file=sys.stderr)
        return 2
