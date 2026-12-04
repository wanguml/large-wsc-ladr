#!/usr/bin/env python3
"""Solve the full OR-Library railway Set Cover LP without making model calls.

The sparse model loader is shared with the full-instance MILP benchmark. Results
contain the verified LP support and row dual values, not a million-column vector.
"""

from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path
from typing import Any

import highspy
import numpy as np

from railway_milp_benchmark import DATA_ROOT, checkpoint, load_column_model


def solve(path: Path, time_limit: float, threads: int, tolerance: float) -> dict[str, Any]:
    lp, metadata = load_column_model(path)
    lp.integrality_ = []
    # Upper bounds are redundant for positive-cost Set Cover, but their dual
    # multipliers can make row duals alone invalid as Set Cover prices.
    lp.col_upper_ = np.full(lp.num_col_, highspy.kHighsInf, dtype=np.float64)
    setup_started = time.monotonic()
    highs = highspy.Highs()
    highs.setOptionValue("time_limit", time_limit)
    highs.setOptionValue("threads", threads)
    highs.setOptionValue("output_flag", False)
    if highs.passModel(lp) != highspy.HighsStatus.kOk:
        raise RuntimeError(f"HiGHS rejected LP model: {path}")
    setup_seconds = time.monotonic() - setup_started

    solve_started = time.monotonic()
    run_status = highs.run()
    solve_seconds = time.monotonic() - solve_started
    solution = highs.getSolution()
    info = highs.getInfo()
    model_status = highs.modelStatusToString(highs.getModelStatus())
    result: dict[str, Any] = {
        "algorithm": "full-railway-set-cover-lp-v1",
        "instance": path.stem,
        "source": str(path.resolve()),
        **metadata,
        "solver_version": highs.version(),
        "time_limit_seconds": time_limit,
        "threads": threads,
        "solver_setup_seconds": setup_seconds,
        "solve_seconds": solve_seconds,
        "total_elapsed_seconds": metadata["load_seconds"] + setup_seconds + solve_seconds,
        "highs_run_status": str(run_status),
        "model_status": model_status,
        "primal_objective": float(info.objective_function_value)
        if math.isfinite(info.objective_function_value)
        else None,
        "support_tolerance": tolerance,
    }
    if not solution.value_valid:
        result.update(primal_feasible=False, support=None, support_count=None, minimum_coverage=None)
        return result

    x = np.asarray(solution.col_value, dtype=np.float64)
    support = np.flatnonzero(x > tolerance)
    starts = np.asarray(lp.a_matrix_.start_)
    row_indices = np.asarray(lp.a_matrix_.index_)
    coverage = np.zeros(lp.num_row_, dtype=np.float64)
    for column in support:
        coverage[row_indices[starts[column] : starts[column + 1]]] += x[column]
    objective = float(np.dot(np.asarray(lp.col_cost_)[support], x[support]))
    feasible = bool(np.min(coverage) >= 1.0 - 1e-6)
    result.update(
        primal_feasible=feasible,
        verified_objective=objective,
        minimum_coverage=float(np.min(coverage)),
        support_count=int(support.size),
        fractional_support_count=int(np.count_nonzero((x[support] > tolerance) & (x[support] < 1.0 - tolerance))),
        support=[
            {
                "set_one_based": int(column + 1),
                "x": float(x[column]),
                "weight": float(lp.col_cost_[column]),
            }
            for column in support
        ],
    )
    if solution.dual_valid:
        row_dual = np.asarray(solution.row_dual, dtype=np.float64)
        if np.any(np.diff(starts) == 0):
            raise ValueError("dual-price verification requires nonempty candidate sets")
        reduced_costs = np.asarray(lp.col_cost_) - np.add.reduceat(row_dual[row_indices], starts[:-1])
        result["dual_y"] = [float(value) for value in row_dual]
        result["dual_objective"] = float(row_dual.sum())
        result["minimum_reduced_cost"] = float(reduced_costs.min())
        result["dual_feasible"] = bool(row_dual.min() >= -1e-7 and reduced_costs.min() >= -1e-7)
    else:
        result["dual_y"] = None
        result["dual_objective"] = None
        result["minimum_reduced_cost"] = None
        result["dual_feasible"] = False
    # This is the full model, so an optimal HiGHS status together with an
    # independently checked feasible primal solution certifies the full LP.
    result["full_lp_certified"] = bool(model_status == "Optimal" and feasible)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("instances", nargs="+", help="OR-Library instance names, e.g. rail2536")
    parser.add_argument("--data-root", default=str(DATA_ROOT))
    parser.add_argument("--time-limit", type=float, default=120.0)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--support-tolerance", type=float, default=1e-8)
    parser.add_argument("--output-dir", default="experiments/results/railway_full_lp")
    parser.add_argument("--restart", action="store_true")
    args = parser.parse_args()
    if args.time_limit <= 0 or args.threads <= 0 or not 0 < args.support_tolerance < 1e-3:
        parser.error("time limit and threads must be positive; support tolerance must be in (0, 1e-3)")
    data_root = Path(args.data_root)
    output_dir = Path(args.output_dir)
    for name in args.instances:
        source = data_root / (name if name.endswith(".txt") else f"{name}.txt")
        if not source.exists():
            parser.error(f"missing instance: {source}")
        output = output_dir / f"{source.stem}_full_lp_t{args.time_limit:g}.json"
        if output.exists() and not args.restart:
            print(f"Skipping existing result {output}")
            continue
        print(f"Solving full LP for {source.stem} with a {args.time_limit:g}s limit", flush=True)
        result = solve(source, args.time_limit, args.threads, args.support_tolerance)
        checkpoint(output, result)
        print(
            f"{source.stem}: status={result['model_status']}, "
            f"LP={result.get('verified_objective')}, support={result['support_count']}, "
            f"solve={result['solve_seconds']:.2f}s; saved {output}",
            flush=True,
        )


if __name__ == "__main__":
    main()
