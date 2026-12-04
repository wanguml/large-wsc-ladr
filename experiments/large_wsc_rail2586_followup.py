#!/usr/bin/env python3
"""Run separate rail2586 block-size and time-allocation studies sequentially.

cap64/run need --run-claude and may make three new calls. split50 is local
only and reuses the saved cap-32/cap-256 decompositions. Existing results are
preserved by the underlying resumable runners. No manuscript compilation.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def commands(stage):
    if stage == "cap64":
        return [[sys.executable, str(ROOT / "experiments/large_wsc_block_scale.py"),
                 "run", "--run-claude", "--protocol",
                 str(ROOT / "Large_WSC_Instances/block_scale_rail2586_n64_protocol.json"),
                 "--output-dir", str(ROOT / "experiments/results/large_wsc_rail2586_n64_v1")]]
    if stage != "split50":
        raise ValueError(stage)
    result = []
    for cap in (32, 256):
        common = ["--protocol", str(ROOT / f"Large_WSC_Instances/rail2586_n{cap}_split50_protocol.json"),
                  "--output-root", str(ROOT / f"experiments/results/rail2586_n{cap}_split50_v1"),
                  "--method", "reverse-hybrid"]
        for action in ("run", "summarize"):
            result.append([sys.executable,
                           str(ROOT / "experiments/large_wsc_decomposition_guided_search.py"),
                           action, *common])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("cap64", "split50", "run"))
    parser.add_argument("--run-claude", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.stage in ("cap64", "run") and not args.run_claude and not args.dry_run:
        parser.error("Add --run-claude to authorize up to three cap-64 queries")
    stages = ("cap64", "split50") if args.stage == "run" else (args.stage,)
    for stage in stages:
        print(f"Study: {stage}", flush=True)
        for command in commands(stage):
            print("Running:", " ".join(command), flush=True)
            if not args.dry_run:
                subprocess.run(command, cwd=ROOT, check=True)


if __name__ == "__main__":
    main()
