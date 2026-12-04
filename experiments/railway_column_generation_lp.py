#!/usr/bin/env python3
"""Certify a full railway Set Cover LP by pricing outside a frozen pool.

Each iteration solves an unrestricted-variable Set Cover LP on the current
candidate pool, then scans every source column for negative reduced cost.
The run is local-only and writes a checkpoint even when the time cap is hit.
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

from railway_milp_benchmark import checkpoint, load_column_model


def restricted_lp(full: highspy.HighsLp, pool: list[int], time_limit: float, threads: int) -> tuple[highspy.Highs, highspy.HighsLp, float]:
    full_starts = np.asarray(full.a_matrix_.start_)
    full_indices = np.asarray(full.a_matrix_.index_)
    starts = np.empty(len(pool) + 1, dtype=np.int64)
    starts[0] = 0
    for offset, column in enumerate(pool):
        starts[offset + 1] = starts[offset] + full_starts[column + 1] - full_starts[column]
    indices = np.empty(int(starts[-1]), dtype=np.int32)
    for offset, column in enumerate(pool):
        indices[starts[offset] : starts[offset + 1]] = full_indices[full_starts[column] : full_starts[column + 1]]

    lp = highspy.HighsLp()
    lp.num_col_ = len(pool)
    lp.num_row_ = full.num_row_
    lp.col_cost_ = np.asarray(full.col_cost_)[pool]
    lp.col_lower_ = np.zeros(len(pool), dtype=np.float64)
    lp.col_upper_ = np.full(len(pool), highspy.kHighsInf, dtype=np.float64)
    lp.row_lower_ = np.ones(full.num_row_, dtype=np.float64)
    lp.row_upper_ = np.full(full.num_row_, highspy.kHighsInf, dtype=np.float64)
    lp.a_matrix_.format_ = highspy.MatrixFormat.kColwise
    lp.a_matrix_.num_col_ = len(pool)
    lp.a_matrix_.num_row_ = full.num_row_
    lp.a_matrix_.start_ = starts
    lp.a_matrix_.index_ = indices
    lp.a_matrix_.value_ = np.ones(len(indices), dtype=np.float64)

    highs = highspy.Highs()
    highs.setOptionValue("time_limit", time_limit)
    highs.setOptionValue("threads", threads)
    highs.setOptionValue("output_flag", False)
    if highs.passModel(lp) != highspy.HighsStatus.kOk:
        raise RuntimeError("HiGHS rejected restricted LP")
    started = time.monotonic()
    highs.run()
    return highs, lp, time.monotonic() - started


def run(source: Path, case_path: Path, seconds: float, threads: int, batch_size: int, max_iterations: int, tolerance: float) -> dict[str, Any]:
    started = time.monotonic()
    full, metadata = load_column_model(source)
    case = json.loads(case_path.read_text(encoding="utf-8"))
    if case.get("instance_sha256") != metadata["instance_sha256"]:
        raise ValueError("frozen case does not match the source instance")
    original = case.get("candidate_pool_indices_one_based")
    if not isinstance(original, list) or not original:
        raise ValueError("frozen case has no candidate pool")
    if any(type(i) is not int or not 1 <= i <= full.num_col_ for i in original):
        raise ValueError("frozen case has invalid candidate indices")
    pool_set = {i - 1 for i in original}
    pool = sorted(pool_set)
    full_starts = np.asarray(full.a_matrix_.start_)
    full_indices = np.asarray(full.a_matrix_.index_)
    costs = np.asarray(full.col_cost_)
    if np.any(np.diff(full_starts) == 0):
        raise ValueError("pricing requires nonempty source candidate sets")
    deadline = started + seconds
    history: list[dict[str, Any]] = []
    result: dict[str, Any] = {
        "algorithm": "full-railway-lp-column-generation-v1",
        "instance": source.stem,
        "source": str(source.resolve()),
        "initial_case": str(case_path.resolve()),
        "initial_pool_sha256": case.get("candidate_pool_sha256"),
        **metadata,
        "solver_version": highspy.Highs().version(),
        "time_limit_seconds": seconds,
        "threads": threads,
        "batch_size": batch_size,
        "max_iterations": max_iterations,
        "pricing_tolerance": tolerance,
        "iterations": history,
        "full_lp_certified": False,
    }
    for iteration in range(1, max_iterations + 1):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            result["stop_reason"] = "wall_time_limit"
            break
        highs, lp, solve_seconds = restricted_lp(full, pool, remaining, threads)
        status = highs.modelStatusToString(highs.getModelStatus())
        solution = highs.getSolution()
        row: dict[str, Any] = {
            "iteration": iteration,
            "pool_size": len(pool),
            "model_status": status,
            "solve_seconds": solve_seconds,
        }
        history.append(row)
        if status != "Optimal" or not solution.value_valid or not solution.dual_valid:
            result["stop_reason"] = "restricted_lp_not_optimal"
            break
        x = np.asarray(solution.col_value)
        y = np.asarray(solution.row_dual)
        support_positions = np.flatnonzero(x > 1e-8)
        coverage = np.zeros(full.num_row_, dtype=np.float64)
        for position in support_positions:
            column = pool[position]
            coverage[full_indices[full_starts[column] : full_starts[column + 1]]] += x[position]
        if coverage.min() < 1.0 - 1e-6:
            raise RuntimeError("restricted LP solution failed full-universe coverage check")
        objective = float(np.dot(costs[np.asarray(pool)[support_positions]], x[support_positions]))
        if not math.isclose(objective, float(y.sum()), rel_tol=1e-7, abs_tol=1e-5):
            raise RuntimeError("restricted LP primal and dual values disagree")
        prices = np.add.reduceat(y[full_indices], full_starts[:-1])
        reduced_costs = costs - prices
        outside = np.ones(full.num_col_, dtype=np.bool_)
        outside[list(pool_set)] = False
        negative = np.flatnonzero(outside & (reduced_costs < -tolerance))
        positive_prices = prices > 0
        scale = min(1.0, float(np.min(costs[positive_prices] / prices[positive_prices]))) if np.any(positive_prices) else 1.0
        row.update(
            restricted_lp_value=objective,
            full_dual_lower_bound=scale * float(y.sum()),
            dual_scale=scale,
            negative_outside_columns=int(negative.size),
            minimum_reduced_cost=float(reduced_costs.min()),
            support_count=int(support_positions.size),
        )
        result.update(
            restricted_lp_value=objective,
            full_dual_lower_bound=scale * float(y.sum()),
            final_pool_size=len(pool),
            support=[
                {"set_one_based": int(pool[position] + 1), "x": float(x[position]), "weight": float(costs[pool[position]])}
                for position in support_positions
            ],
            dual_y=[float(value) for value in y],
        )
        if negative.size == 0:
            result["full_lp_certified"] = True
            result["stop_reason"] = "no_negative_reduced_cost_columns"
            break
        selected = negative[np.lexsort((negative, reduced_costs[negative]))[:batch_size]]
        pool_set.update(map(int, selected))
        pool.extend(map(int, selected))
        pool.sort()
        row["columns_added"] = [int(column + 1) for column in selected]
    else:
        result["stop_reason"] = "max_iterations"
    result["total_elapsed_seconds"] = time.monotonic() - started
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True)
    parser.add_argument("--source", help="original OR-Library .txt; defaults to the case's instance_path")
    parser.add_argument("--time-limit", type=float, default=180.0)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--batch-size", type=int, default=500)
    parser.add_argument("--max-iterations", type=int, default=20)
    parser.add_argument("--pricing-tolerance", type=float, default=1e-7)
    parser.add_argument("--output", required=True)
    parser.add_argument("--restart", action="store_true")
    args = parser.parse_args()
    if args.time_limit <= 0 or args.threads <= 0 or args.batch_size <= 0 or args.max_iterations <= 0 or args.pricing_tolerance <= 0:
        parser.error("time, threads, batch size, iteration count, and tolerance must be positive")
    output = Path(args.output)
    if output.exists() and not args.restart:
        parser.error(f"refusing to overwrite {output}")
    case_path = Path(args.case)
    case = json.loads(case_path.read_text(encoding="utf-8"))
    source = Path(args.source or case["instance_path"])
    result = run(source, case_path, args.time_limit, args.threads, args.batch_size, args.max_iterations, args.pricing_tolerance)
    checkpoint(output, result)
    print(
        f"{result['instance']}: certified={result['full_lp_certified']}, "
        f"restricted LP={result.get('restricted_lp_value')}, "
        f"full dual lower bound={result.get('full_dual_lower_bound')}, "
        f"iterations={len(result['iterations'])}, stop={result['stop_reason']}; saved {output}",
        flush=True,
    )


if __name__ == "__main__":
    main()
