"""Compile evaluator catalogs to label-free, single-fault runtime plans."""

import argparse
import copy
import json
from pathlib import Path

from .fault_spec import load_faults


ROOT = Path(__file__).resolve().parents[1]


def compile_plan(fault_id: str | None = None) -> dict:
    if fault_id is None:
        return {"version": "0.1", "target": None, "mutations": []}
    faults = load_faults(ROOT / "benchmark/faults")
    if fault_id not in faults:
        raise ValueError(f"Unknown fault ID: {fault_id}")
    fault = faults[fault_id]
    return {
        "version": "0.1",
        "target": copy.deepcopy(fault["target"]),
        "mutations": copy.deepcopy(fault["mutations"]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fault", help="Omit for a baseline/no-mutation plan")
    args = parser.parse_args()
    print(json.dumps(compile_plan(args.fault), separators=(",", ":"), allow_nan=False))


if __name__ == "__main__":
    main()
