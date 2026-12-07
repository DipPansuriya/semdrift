"""Generate deterministic CLI/Action smoke fixtures, not an FPR experiment."""

import argparse
import json
from pathlib import Path


def generate(directory: Path):
    directory.mkdir(parents=True, exist_ok=False)
    baseline = [
        {"version": "0.1", "service": "quickstart", "operation": "quote", "status": 200,
         "body": {"amount": 1000 + index * 10}}
        for index in range(100)
    ]
    scenarios = {
        "baseline": baseline,
        "candidate-clean": list(reversed(baseline)),
        "candidate-high": [{**row, "body": {"amount": row["body"]["amount"] / 100}} for row in baseline],
        "candidate-medium": [{**row, "body": {"amount": row["body"]["amount"] + 2000}} for row in baseline],
        "candidate-small": baseline[:10],
    }
    for name, records in scenarios.items():
        (directory / f"{name}.jsonl").write_text(
            "".join(json.dumps(row, allow_nan=False) + "\n" for row in records), encoding="utf-8",
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    generate(parser.parse_args().output_dir)


if __name__ == "__main__":
    main()
