#!/usr/bin/env python3
"""Benchmark HiGHS on the large OR-Library railway Set Cover instances.

The input is loaded directly into a column-wise sparse MILP to avoid creating
one Python object per incidence.  Each completed run is saved independently,
so a batch can be resumed without repeating finished instances.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import resource
import time
from pathlib import Path
from typing import Any

try:
    import highspy
    import numpy as np
except ModuleNotFoundError as error:  # pragma: no cover
    raise SystemExit(
        "highspy and NumPy are required; install them in the selected Python environment"
    ) from error


ROOT = Path(__file__).resolve().parent
DATA_ROOT = ROOT / "data_sources" / "orlib"
DEFAULT_INSTANCES = ("rail2536", "rail2586", "rail4284", "rail4872")


def load_column_model(path: Path) -> tuple[highspy.HighsLp, dict[str, Any]]:
    started = time.monotonic()
    source_bytes = path.read_bytes()
    raw = np.fromstring(source_bytes.decode("utf-8"), dtype=np.int64, sep=" ")
    if raw.size < 2:
        raise ValueError(f"invalid OR-Library instance: {path}")
    rows, columns = int(raw[0]), int(raw[1])
    costs = np.empty(columns, dtype=np.float64)
    starts = np.empty(columns + 1, dtype=np.int64)
    incidence_count = int(raw.size - 2 - 2 * columns)
    if incidence_count < 0:
        raise ValueError(f"invalid column count in {path}")
    indices = np.empty(incidence_count, dtype=np.int32)
    values = np.ones(incidence_count, dtype=np.float64)

    cursor = 2
    incidence_cursor = 0
    starts[0] = 0
    for column in range(columns):
        if cursor + 2 > raw.size:
            raise ValueError(f"truncated column {column + 1} in {path}")
        cost, count = int(raw[cursor]), int(raw[cursor + 1])
        cursor += 2
        end = cursor + count
        if end > raw.size:
            raise ValueError(f"truncated row list for column {column + 1} in {path}")
        row_ids = raw[cursor:end]
        if np.any(row_ids < 1) or np.any(row_ids > rows):
            raise ValueError(f"invalid row index in column {column + 1} of {path}")
        costs[column] = cost
        indices[incidence_cursor : incidence_cursor + count] = row_ids - 1
        incidence_cursor += count
        starts[column + 1] = incidence_cursor
        cursor = end
    if cursor != raw.size or incidence_cursor != incidence_count:
        raise ValueError(f"unexpected trailing data in {path}")

    lp = highspy.HighsLp()
    lp.num_col_ = columns
    lp.num_row_ = rows
    lp.col_cost_ = costs
    lp.col_lower_ = np.zeros(columns, dtype=np.float64)
    lp.col_upper_ = np.ones(columns, dtype=np.float64)
    lp.row_lower_ = np.ones(rows, dtype=np.float64)
    lp.row_upper_ = np.full(rows, highspy.kHighsInf, dtype=np.float64)
    lp.integrality_ = [highspy.HighsVarType.kInteger] * columns
    lp.a_matrix_.format_ = highspy.MatrixFormat.kColwise
    lp.a_matrix_.num_col_ = columns
    lp.a_matrix_.num_row_ = rows
    lp.a_matrix_.start_ = starts
    lp.a_matrix_.index_ = indices
    lp.a_matrix_.value_ = values
    metadata = {
        "rows": rows,
        "columns": columns,
        "nonzeros": incidence_count,
        "minimum_cost": int(costs.min()),
        "maximum_cost": int(costs.max()),
        "instance_sha256": hashlib.sha256(source_bytes).hexdigest(),
        "load_seconds": time.monotonic() - started,
    }
    return lp, metadata


def load_mip_start(path: Path, lp: highspy.HighsLp, instance_sha256: str) -> tuple[np.ndarray, dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"MIP-start file must contain a JSON object: {path}")
    recorded_hash = data.get("instance_sha256")
    if recorded_hash != instance_sha256:
        raise ValueError(f"MIP start has a missing or mismatched instance SHA-256: {path}")
    source_field = (
        "local_optimum_sets_one_based"
        if "local_optimum_sets_one_based" in data
        else "selected_sets_one_based"
    )
    selected_one_based = data.get(source_field)
    if not isinstance(selected_one_based, list) or not selected_one_based:
        raise ValueError(f"MIP start has no selected sets: {path}")
    if any(type(index) is not int or index < 1 or index > lp.num_col_ for index in selected_one_based):
        raise ValueError(f"MIP start contains invalid set indices: {path}")
    if len(set(selected_one_based)) != len(selected_one_based):
        raise ValueError(f"MIP start contains duplicate set indices: {path}")
    selected = np.asarray(selected_one_based, dtype=np.int64) - 1
    starts = np.asarray(lp.a_matrix_.start_)
    row_indices = np.asarray(lp.a_matrix_.index_)
    covered = np.zeros(lp.num_row_, dtype=np.bool_)
    for column in selected:
        covered[row_indices[starts[column] : starts[column + 1]]] = True
    if not np.all(covered):
        raise ValueError(f"MIP start does not cover the full instance: {path}")
    weight = float(np.asarray(lp.col_cost_)[selected].sum())
    recorded_weight = data.get(
        "local_optimum_weight", data.get("solver_weight", data.get("primal_bound"))
    )
    if recorded_weight is not None and not math.isclose(weight, float(recorded_weight), abs_tol=1e-8):
        raise ValueError(f"MIP-start weight {weight:g} disagrees with recorded {recorded_weight}: {path}")
    values = np.zeros(lp.num_col_, dtype=np.float64)
    values[selected] = 1.0
    return values, {
        "mip_start_file": str(path.resolve()),
        "mip_start_field": source_field,
        "mip_start_weight": weight,
        "mip_start_set_count": len(selected_one_based),
        "mip_start_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }


def solve_instance(
    path: Path,
    time_limit: float,
    threads: int,
    mip_rel_gap: float,
    output_flag: bool,
    mip_start_path: Path | None = None,
) -> dict[str, Any]:
    lp, metadata = load_column_model(path)
    start_values = None
    start_metadata: dict[str, Any] = {}
    if mip_start_path is not None:
        start_values, start_metadata = load_mip_start(
            mip_start_path, lp, metadata["instance_sha256"]
        )
    setup_started = time.monotonic()
    highs = highspy.Highs()
    highs.setOptionValue("time_limit", time_limit)
    highs.setOptionValue("threads", threads)
    highs.setOptionValue("mip_rel_gap", mip_rel_gap)
    highs.setOptionValue("output_flag", output_flag)
    pass_status = highs.passModel(lp)
    if pass_status != highspy.HighsStatus.kOk:
        raise RuntimeError(f"HiGHS rejected {path}: {pass_status}")
    if start_values is not None:
        columns = np.arange(lp.num_col_, dtype=np.int32)
        start_status = highs.setSolution(lp.num_col_, columns, start_values)
        if start_status != highspy.HighsStatus.kOk:
            raise RuntimeError(f"HiGHS rejected MIP start {mip_start_path}: {start_status}")
    solver_setup_seconds = time.monotonic() - setup_started

    started = time.monotonic()
    run_status = highs.run()
    solve_seconds = time.monotonic() - started
    model_status = highs.getModelStatus()
    info = highs.getInfo()
    solution = highs.getSolution()
    result: dict[str, Any] = {
        "status": "complete",
        "instance": path.stem,
        "source": str(path),
        **metadata,
        **start_metadata,
        "solver_version": highs.version(),
        "solver_setup_seconds": solver_setup_seconds,
        "total_elapsed_seconds": metadata["load_seconds"] + solver_setup_seconds + solve_seconds,
        "time_limit_seconds": time_limit,
        "threads": threads,
        "requested_mip_relative_gap": mip_rel_gap,
        "highs_run_status": str(run_status),
        "model_status": highs.modelStatusToString(model_status),
        "solve_seconds": solve_seconds,
        "mip_node_count": int(info.mip_node_count),
        "mip_gap": float(info.mip_gap) if math.isfinite(info.mip_gap) else None,
        "dual_bound": (
            float(info.mip_dual_bound)
            if math.isfinite(info.mip_dual_bound)
            else None
        ),
        "maximum_resident_set_size": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    }
    if solution.value_valid:
        selected = np.flatnonzero(np.asarray(solution.col_value) > 0.5)
        objective = float(lp.col_cost_[selected].sum())
        coverage = np.zeros(lp.num_row_, dtype=np.int32)
        starts = np.asarray(lp.a_matrix_.start_)
        row_indices = np.asarray(lp.a_matrix_.index_)
        for column in selected:
            coverage[row_indices[starts[column] : starts[column + 1]]] += 1
        result.update(
            primal_bound=objective,
            selected_set_count=int(selected.size),
            selected_sets_one_based=[int(index + 1) for index in selected],
            solution_covers_universe=bool(np.all(coverage >= 1)),
            minimum_coverage=int(coverage.min()),
        )
    else:
        result.update(
            primal_bound=None,
            selected_set_count=None,
            selected_sets_one_based=None,
            solution_covers_universe=False,
            minimum_coverage=None,
        )
    start_weight = start_metadata.get("mip_start_weight")
    verified_weights = [weight for weight in (result["primal_bound"], start_weight) if weight is not None]
    result["best_verified_weight"] = min(verified_weights) if verified_weights else None
    return result


def checkpoint(path: Path, result: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(result, indent=2), encoding="utf-8")
    temporary.replace(path)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("instances", nargs="*", default=list(DEFAULT_INSTANCES))
    parser.add_argument("--data-root", default=str(DATA_ROOT))
    parser.add_argument("--time-limit", type=float, default=60.0)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--mip-rel-gap", type=float, default=0.0)
    parser.add_argument(
        "--mip-start-case",
        help="JSON frozen case or prior full-instance result with original one-based set indices; requires one instance",
    )
    parser.add_argument(
        "--output-dir", default="experiments/results/railway_milp"
    )
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("--restart", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.time_limit <= 0 or args.threads <= 0 or args.mip_rel_gap < 0:
        raise ValueError("time limit and threads must be positive; gap cannot be negative")
    data_root = Path(args.data_root)
    output_dir = Path(args.output_dir)
    if args.mip_start_case and len(args.instances) != 1:
        raise ValueError("--mip-start-case requires exactly one instance")
    mip_start_path = Path(args.mip_start_case) if args.mip_start_case else None
    if mip_start_path is not None and not mip_start_path.exists():
        raise ValueError(f"missing MIP-start case: {mip_start_path}")
    for name in args.instances:
        path = data_root / (name if name.endswith(".txt") else f"{name}.txt")
        if not path.exists():
            raise ValueError(f"missing instance: {path}")
        run_kind = "highs_warm" if mip_start_path is not None else "highs"
        result_path = output_dir / f"{path.stem}_{run_kind}_t{args.time_limit:g}.json"
        if result_path.exists() and not args.restart:
            print(f"Skipping existing result {result_path}")
            continue
        print(f"Loading and solving {path.stem} with a {args.time_limit:g}s limit")
        result = solve_instance(
            path,
            args.time_limit,
            args.threads,
            args.mip_rel_gap,
            not args.quiet,
            mip_start_path,
        )
        checkpoint(result_path, result)
        print(
            f"{path.stem}: status={result['model_status']}, "
            f"primal={result['primal_bound']}, dual={result['dual_bound']}, "
            f"gap={result['mip_gap']}, solve={result['solve_seconds']:.2f}s"
        )
        print(f"Saved {result_path}")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError) as error:
        raise SystemExit(f"error: {error}") from error
