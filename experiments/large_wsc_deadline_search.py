#!/usr/bin/env python3
"""Anytime global and neighborhood search for large railway WSC instances.

The program starts from a verified full cover and records every strict
improvement together with its wall-clock discovery time.  It supports four
local-only search modes and one mode that consumes, but never generates, LLM
neighborhood proposals:

* ``full-highs`` solves the complete MILP with a warm start;
* ``restricted-master`` solves one global MILP over an LP-ranked column pool;
* ``classical-lns`` uses deterministic/random destroy neighborhoods and exact
  HiGHS repair;
* ``hybrid`` runs the restricted master and then classical LNS; and
* ``lns-then-master`` runs classical LNS and then rebuilds and solves the
  restricted master from the resulting incumbent; and
* ``llm-lns`` applies the same exact repair engine to externally proposed
  destroy neighborhoods.

No model is called by this program.  ``--prompt-output`` writes a compact
prompt for a separate LLM call.  The response format is
``{"neighborhoods":[{"destroy_sets":[1,2,3]}]}``, using original one-based
candidate-set indices.  Every resulting cover is checked locally.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import time
from pathlib import Path
from typing import Any, Iterable

import highspy
import numpy as np

from large_wsc_instances import (
    SparseInstance,
    build_local_lp,
    candidate_counts_for_rows,
    load_sparse_instance,
    reverse_delete,
    target_coverage_counts,
)
from railway_milp_benchmark import DATA_ROOT, checkpoint


ALGORITHM = "large-wsc-anytime-global-lns-v1"
REFERENCE_2019 = {
    "rail507": 174,
    "rail516": 182,
    "rail582": 211,
    "rail2536": 690,
    "rail2586": 944,
    "rail4284": 1062,
    "rail4872": 1527,
}
SET_FIELDS = (
    "best_sets_one_based",
    "returned_sets_one_based",
    "incumbent_sets_one_based",
    "selected_sets_one_based",
    "local_optimum_sets_one_based",
    "best_baseline_sets_one_based",
)


def read_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"expected a JSON object: {path}")
    return value


def extract_sets(data: dict[str, Any], maximum: int) -> tuple[list[int], str]:
    field = next((name for name in SET_FIELDS if isinstance(data.get(name), list)), None)
    if field is None and isinstance(data.get("combined"), dict):
        return extract_sets(data["combined"], maximum)
    if field is None:
        raise ValueError("JSON object contains no recognized cover field")
    raw = data[field]
    if any(type(value) is not int or not 1 <= value <= maximum for value in raw):
        raise ValueError(f"invalid one-based set index in {field}")
    return sorted(set(value - 1 for value in raw)), field


def verify_full_cover(instance: SparseInstance, columns: Iterable[int]) -> list[int]:
    selected = sorted(set(map(int, columns)))
    if not selected:
        raise ValueError("cover is empty")
    if selected[0] < 0 or selected[-1] >= instance.columns:
        raise ValueError("cover contains an out-of-range set index")
    coverage = target_coverage_counts(instance, list(range(instance.rows)), selected)
    if np.any(coverage < 1):
        missing = (np.flatnonzero(coverage < 1)[:10] + 1).tolist()
        raise ValueError(f"cover misses universe elements {missing}")
    return reverse_delete(instance, list(range(instance.rows)), selected)


def cover_weight(instance: SparseInstance, columns: Iterable[int]) -> float:
    selected = np.fromiter(columns, dtype=np.int64)
    return float(instance.costs[selected].sum()) if selected.size else 0.0


def load_lp_information(
    path: Path | None, instance: SparseInstance
) -> tuple[np.ndarray, np.ndarray, np.ndarray, float | None, bool]:
    """Return x, dual y, reduced costs, LP value, and certification flag."""
    x = np.zeros(instance.columns, dtype=np.float64)
    y = np.zeros(instance.rows, dtype=np.float64)
    value: float | None = None
    certified = False
    if path is not None:
        data = read_object(path)
        recorded_hash = data.get("instance_sha256")
        if recorded_hash not in (None, instance.metadata["instance_sha256"]):
            raise ValueError("LP result does not match the source instance")
        for item in data.get("support", []):
            if not isinstance(item, dict):
                raise ValueError("invalid LP support entry")
            index, amount = item.get("set_one_based"), item.get("x")
            if type(index) is not int or not 1 <= index <= instance.columns:
                raise ValueError("invalid LP support index")
            if not isinstance(amount, (int, float)) or amount < 0:
                raise ValueError("invalid LP support value")
            x[index - 1] = float(amount)
        raw_y = data.get("dual_y")
        if isinstance(raw_y, list) and len(raw_y) == instance.rows:
            y = np.asarray(raw_y, dtype=np.float64)
        raw_value = data.get("restricted_lp_value", data.get("verified_objective"))
        if isinstance(raw_value, (int, float)):
            value = float(raw_value)
        certified = bool(data.get("full_lp_certified", data.get("dual_feasible", False)))
    dual_mass = np.add.reduceat(y[instance.row_indices], instance.starts[:-1])
    reduced_cost = instance.costs - dual_mass
    return x, y, reduced_cost, value, certified


def load_optional_pool(path: Path | None, instance: SparseInstance) -> list[int]:
    if path is None:
        return []
    data = read_object(path)
    if data.get("instance_sha256") not in (None, instance.metadata["instance_sha256"]):
        raise ValueError("candidate-pool file does not match the instance")
    raw = data.get("candidate_pool_indices_one_based")
    if not isinstance(raw, list):
        raise ValueError("candidate-pool file has no candidate_pool_indices_one_based")
    if any(type(value) is not int or not 1 <= value <= instance.columns for value in raw):
        raise ValueError("candidate-pool file contains an invalid index")
    return sorted(set(value - 1 for value in raw))


def build_ranked_master_pool(
    instance: SparseInstance,
    incumbent: list[int],
    x: np.ndarray,
    reduced_cost: np.ndarray,
    extra: list[int],
    maximum: int,
) -> list[int]:
    mandatory = set(incumbent) | set(extra) | set(map(int, np.flatnonzero(x > 1e-9)))
    if len(mandatory) > maximum:
        raise ValueError(
            f"mandatory master columns ({len(mandatory):,}) exceed cap ({maximum:,})"
        )
    remaining = maximum - len(mandatory)
    outside = np.ones(instance.columns, dtype=np.bool_)
    if mandatory:
        outside[list(mandatory)] = False
    candidates = np.flatnonzero(outside)
    if remaining < candidates.size:
        # Reduced cost is primary; fractional membership and original index
        # make the ranking deterministic.
        order = np.lexsort((candidates, -x[candidates], reduced_cost[candidates]))
        candidates = candidates[order[:remaining]]
    return sorted(mandatory | set(map(int, candidates)))


def direct_full_lp(instance: SparseInstance) -> highspy.HighsLp:
    lp = highspy.HighsLp()
    lp.num_col_ = instance.columns
    lp.num_row_ = instance.rows
    lp.col_cost_ = instance.costs
    lp.col_lower_ = np.zeros(instance.columns, dtype=np.float64)
    lp.col_upper_ = np.ones(instance.columns, dtype=np.float64)
    lp.row_lower_ = np.ones(instance.rows, dtype=np.float64)
    lp.row_upper_ = np.full(instance.rows, highspy.kHighsInf, dtype=np.float64)
    lp.integrality_ = [highspy.HighsVarType.kInteger] * instance.columns
    lp.a_matrix_.format_ = highspy.MatrixFormat.kColwise
    lp.a_matrix_.num_col_ = instance.columns
    lp.a_matrix_.num_row_ = instance.rows
    lp.a_matrix_.start_ = instance.starts
    lp.a_matrix_.index_ = instance.row_indices
    lp.a_matrix_.value_ = np.ones(instance.row_indices.size, dtype=np.float64)
    return lp


def append_event(
    events: list[dict[str, Any]],
    experiment_started: float,
    instance: SparseInstance,
    selected: list[int],
    source: str,
    details: dict[str, Any] | None = None,
) -> bool:
    selected = verify_full_cover(instance, selected)
    weight = cover_weight(instance, selected)
    if events and weight >= float(events[-1]["weight"]) - 1e-9:
        return False
    record: dict[str, Any] = {
        "elapsed_seconds": time.monotonic() - experiment_started,
        "weight": weight,
        "source": source,
        "set_count": len(selected),
        "sets_one_based": [column + 1 for column in selected],
    }
    if details:
        record["details"] = details
    events.append(record)
    return True


def solve_master(
    instance: SparseInstance,
    pool: list[int],
    incumbent: list[int],
    seconds: float,
    threads: int,
    experiment_started: float,
    events: list[dict[str, Any]],
    source: str,
    full_model: bool = False,
) -> tuple[list[int], dict[str, Any]]:
    if seconds <= 0:
        return incumbent, {"skipped": True, "reason": "no allocated time"}
    pool = list(range(instance.columns)) if full_model else sorted(set(pool))
    pool_set = set(pool)
    if not set(incumbent).issubset(pool_set):
        raise ValueError("master pool omits an incumbent set")
    lp = direct_full_lp(instance) if full_model else build_local_lp(
        instance, list(range(instance.rows)), pool
    )
    highs = highspy.Highs()
    highs.setOptionValue("time_limit", seconds)
    highs.setOptionValue("threads", threads)
    highs.setOptionValue("mip_rel_gap", 0.0)
    highs.setOptionValue("output_flag", False)
    if highs.passModel(lp) != highspy.HighsStatus.kOk:
        raise RuntimeError("HiGHS rejected the global master")
    position = {column: offset for offset, column in enumerate(pool)}
    start_values = np.zeros(len(pool), dtype=np.float64)
    start_values[[position[column] for column in incumbent]] = 1.0
    indices = np.arange(len(pool), dtype=np.int32)
    if highs.setSolution(len(pool), indices, start_values) != highspy.HighsStatus.kOk:
        raise RuntimeError("HiGHS rejected the global incumbent")

    best = list(incumbent)
    best_weight = cover_weight(instance, best)

    def improving(event: highspy.HighsCallbackEvent) -> None:
        nonlocal best, best_weight
        values = np.asarray(event.data_out.mip_solution)
        if values.size != len(pool):
            return
        chosen = [pool[int(offset)] for offset in np.flatnonzero(values > 0.5)]
        if not chosen:
            return
        try:
            chosen = verify_full_cover(instance, chosen)
        except ValueError:
            return
        weight = cover_weight(instance, chosen)
        if weight < best_weight - 1e-9:
            best, best_weight = chosen, weight
            append_event(
                events,
                experiment_started,
                instance,
                chosen,
                source,
                {
                    "solver_running_time": float(event.data_out.running_time),
                    "mip_dual_bound": float(event.data_out.mip_dual_bound),
                    "mip_gap": float(event.data_out.mip_gap),
                },
            )

    highs.cbMipImprovingSolution.subscribe(improving)
    solve_started = time.monotonic()
    run_status = highs.run()
    solve_seconds = time.monotonic() - solve_started
    solution = highs.getSolution()
    if solution.value_valid:
        chosen = [pool[int(offset)] for offset in np.flatnonzero(
            np.asarray(solution.col_value) > 0.5
        )]
        if chosen:
            chosen = verify_full_cover(instance, chosen)
            if cover_weight(instance, chosen) < best_weight - 1e-9:
                best = chosen
                best_weight = cover_weight(instance, chosen)
                append_event(events, experiment_started, instance, best, source)
    info = highs.getInfo()
    return best, {
        "pool_size": len(pool),
        "allocated_seconds": seconds,
        "solve_seconds": solve_seconds,
        "run_status": str(run_status),
        "model_status": highs.modelStatusToString(highs.getModelStatus()),
        "primal_bound": best_weight,
        "dual_bound": float(info.mip_dual_bound) if math.isfinite(info.mip_dual_bound) else None,
        "mip_gap": float(info.mip_gap) if math.isfinite(info.mip_gap) else None,
        "mip_nodes": int(info.mip_node_count),
    }


def parse_llm_neighborhoods(
    path: Path, incumbent: list[int], minimum_size: int, maximum_size: int
) -> list[list[int]]:
    data = read_object(path)
    raw = data.get("neighborhoods")
    if not isinstance(raw, list):
        raise ValueError("LLM response has no neighborhoods list")
    incumbent_set = set(incumbent)
    result: list[list[int]] = []
    seen: set[tuple[int, ...]] = set()
    for item in raw:
        values = item.get("destroy_sets") if isinstance(item, dict) else None
        if not isinstance(values, list) or any(type(value) is not int for value in values):
            continue
        group = tuple(sorted(set(value - 1 for value in values)))
        if (
            len(group) < minimum_size
            or len(group) > maximum_size
            or not set(group).issubset(incumbent_set)
        ):
            continue
        if group not in seen:
            result.append(list(group))
            seen.add(group)
    return result


def classical_neighborhoods(
    incumbent: list[int],
    instance: SparseInstance,
    reduced_cost: np.ndarray,
    count: int,
    destroy_size: int,
    seed: int,
) -> list[list[int]]:
    """Mix a dual-guided ordering with reproducible randomized neighborhoods."""
    dual_mass = instance.costs - reduced_cost
    ordered = sorted(
        incumbent,
        key=lambda column: (
            dual_mass[column] / instance.costs[column],
            -instance.costs[column],
            column,
        ),
    )
    groups: list[list[int]] = []
    for offset in range(0, min(len(ordered), (count // 2) * destroy_size), destroy_size):
        group = ordered[offset : offset + destroy_size]
        if group:
            groups.append(group)
    rng = random.Random(seed)
    while len(groups) < count:
        size = min(destroy_size, len(incumbent))
        groups.append(sorted(rng.sample(incumbent, size)))
    return groups[:count]


def repair_pool(
    instance: SparseInstance,
    residual_rows: list[int],
    removed: list[int],
    master_pool: set[int],
    reduced_cost: np.ndarray,
    maximum: int,
) -> list[int]:
    columns, gains = candidate_counts_for_rows(instance, residual_rows)
    if columns.size == 0:
        raise ValueError("destroy neighborhood has no repair candidates")
    removed_set = set(removed)
    mandatory = removed_set
    if len(mandatory) > maximum:
        raise ValueError("destroy neighborhood exceeds repair-pool cap")
    is_removed = np.fromiter((int(column) in removed_set for column in columns), dtype=np.bool_)
    in_master = np.fromiter((int(column) in master_pool for column in columns), dtype=np.bool_)
    ratios = instance.costs[columns] / gains
    order = np.lexsort(
        (
            columns,
            ratios,
            reduced_cost[columns],
            -in_master.astype(np.int8),
            -is_removed.astype(np.int8),
        )
    )
    chosen = list(map(int, columns[order[:maximum]]))
    chosen_set = set(chosen) | mandatory
    return sorted(chosen_set)


def solve_repair(
    instance: SparseInstance,
    incumbent: list[int],
    removed: list[int],
    master_pool: set[int],
    reduced_cost: np.ndarray,
    seconds: float,
    threads: int,
    maximum_pool: int,
) -> tuple[list[int], dict[str, Any]]:
    removed_set = set(removed)
    if not removed_set or not removed_set.issubset(incumbent):
        raise ValueError("destroy set is not a nonempty subset of the incumbent")
    remaining = sorted(set(incumbent) - removed_set)
    coverage = target_coverage_counts(instance, list(range(instance.rows)), remaining)
    residual = np.flatnonzero(coverage < 1).astype(int).tolist()
    if not residual:
        candidate = verify_full_cover(instance, remaining)
        return candidate, {
            "residual_rows": 0,
            "repair_pool_size": 0,
            "model_status": "redundant-destroyed-sets",
            "solve_seconds": 0.0,
        }
    pool = repair_pool(
        instance, residual, removed, master_pool, reduced_cost, maximum_pool
    )
    lp = build_local_lp(instance, residual, pool)
    highs = highspy.Highs()
    highs.setOptionValue("time_limit", max(0.01, seconds))
    highs.setOptionValue("threads", threads)
    highs.setOptionValue("mip_rel_gap", 0.0)
    highs.setOptionValue("output_flag", False)
    if highs.passModel(lp) != highspy.HighsStatus.kOk:
        raise RuntimeError("HiGHS rejected a repair model")
    position = {column: offset for offset, column in enumerate(pool)}
    start_values = np.zeros(len(pool), dtype=np.float64)
    for column in removed:
        start_values[position[column]] = 1.0
    indices = np.arange(len(pool), dtype=np.int32)
    if highs.setSolution(len(pool), indices, start_values) != highspy.HighsStatus.kOk:
        raise RuntimeError("HiGHS rejected a repair warm start")
    started = time.monotonic()
    highs.run()
    elapsed = time.monotonic() - started
    solution = highs.getSolution()
    added = removed
    if solution.value_valid:
        proposed = [pool[int(offset)] for offset in np.flatnonzero(
            np.asarray(solution.col_value) > 0.5
        )]
        if proposed and np.all(target_coverage_counts(instance, residual, proposed) >= 1):
            added = proposed
    candidate = verify_full_cover(instance, remaining + added)
    info = highs.getInfo()
    return candidate, {
        "destroyed_sets": len(removed),
        "destroyed_weight": cover_weight(instance, removed),
        "residual_rows": len(residual),
        "repair_pool_size": len(pool),
        "added_sets": len(added),
        "added_weight": cover_weight(instance, added),
        "solve_seconds": elapsed,
        "model_status": highs.modelStatusToString(highs.getModelStatus()),
        "dual_bound": float(info.mip_dual_bound) if math.isfinite(info.mip_dual_bound) else None,
    }


def write_llm_prompt(
    path: Path,
    instance: SparseInstance,
    incumbent: list[int],
    master_pool: list[int],
    reduced_cost: np.ndarray,
    maximum_neighborhoods: int,
    minimum_destroy: int,
    maximum_destroy: int,
    deadline: float,
) -> None:
    coverage = target_coverage_counts(instance, list(range(instance.rows)), incumbent)
    incumbent_set = set(incumbent)
    unique_owner = np.full(instance.rows, -1, dtype=np.int64)
    for column in incumbent:
        rows = instance.column_rows(column)
        unique_owner[rows[coverage[rows] == 1]] = column

    # An alternative set connecting uniquely covered elements of two incumbent
    # sets is evidence that those incumbents may be profitable to reopen
    # together. Aggregate this evidence into a compact interaction graph.
    interactions: dict[tuple[int, int], dict[str, Any]] = {}
    for alternative in master_pool:
        if alternative in incumbent_set:
            continue
        owners = np.unique(unique_owner[instance.column_rows(alternative)])
        owners = owners[owners >= 0]
        if owners.size < 2:
            continue
        for left_offset in range(owners.size):
            for right_offset in range(left_offset + 1, owners.size):
                pair = (int(owners[left_offset]), int(owners[right_offset]))
                record = interactions.setdefault(
                    pair,
                    {
                        "count": 0,
                        "best_alternative": alternative,
                        "best_reduced_cost": float(reduced_cost[alternative]),
                    },
                )
                record["count"] += 1
                candidate_key = (float(reduced_cost[alternative]), alternative)
                best = int(record["best_alternative"])
                best_key = (float(record["best_reduced_cost"]), best)
                if candidate_key < best_key:
                    record["best_alternative"] = alternative
                    record["best_reduced_cost"] = float(reduced_cost[alternative])
    ranked_interactions = sorted(
        interactions.items(),
        key=lambda item: (
            -int(item[1]["count"]),
            float(item[1]["best_reduced_cost"]),
            item[0],
        ),
    )
    interaction_degree: dict[int, int] = {column: 0 for column in incumbent}
    for (left, right), record in interactions.items():
        interaction_degree[left] += int(record["count"])
        interaction_degree[right] += int(record["count"])
    lines = [
        "Choose nonlocal destroy neighborhoods for exact repair of a weighted Set Cover incumbent.",
        f"Instance: {instance.name}; universe={instance.rows}; candidates={instance.columns}; current weight={cover_weight(instance, incumbent):g}.",
        f"The total experiment deadline is {deadline:g} seconds. A local MILP solver will optimally or time-limitedly repair each proposed neighborhood.",
        f"Return at most {maximum_neighborhoods} neighborhoods, each removing {minimum_destroy} to {maximum_destroy} listed incumbent sets.",
        "Favor groups whose joint replacement may exploit overlapping alternatives; do not return replacement sets.",
        'Return ONLY JSON as {"neighborhoods":[{"destroy_sets":[12,47]}]}.',
        "Each incumbent row is set-index|weight|dual-mass|uniquely-covered-elements|alternative-interaction-degree|covered-elements:",
    ]
    for column in incumbent:
        rows = instance.column_rows(column)
        unique = int(np.count_nonzero(coverage[rows] == 1))
        dual_mass = float(instance.costs[column] - reduced_cost[column])
        lines.append(
            f"{column + 1}|{instance.costs[column]:g}|{dual_mass:.6g}|{unique}|"
            f"{interaction_degree[column]}|"
            + ",".join(str(int(row) + 1) for row in rows)
        )
    lines.append(
        "Strongest pair interactions are incumbent-a|incumbent-b|connecting-alternative-count|best-alternative|best-alternative-weight|best-alternative-reduced-cost:"
    )
    for (left, right), record in ranked_interactions[:300]:
        alternative = int(record["best_alternative"])
        lines.append(
            f"{left + 1}|{right + 1}|{record['count']}|{alternative + 1}|"
            f"{instance.costs[alternative]:g}|{float(record['best_reduced_cost']):.6g}"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def quality_at_cutoffs(
    events: list[dict[str, Any]], deadline: float, requested: list[float]
) -> list[dict[str, float]]:
    cutoffs = sorted(
        set(value for value in [0.0] + requested + [deadline] if 0 <= value <= deadline)
    )
    initial = float(events[0]["weight"])
    return [
        {
            "seconds": cutoff,
            "best_weight": min(
                [initial]
                + [
                    float(event["weight"])
                    for event in events
                    if float(event["elapsed_seconds"]) <= cutoff
                ]
            ),
        }
        for cutoff in cutoffs
    ]


def run(args: argparse.Namespace) -> dict[str, Any]:
    llm_latency = args.llm_latency_seconds
    llm_cost = args.llm_cost_usd
    if args.mode == "llm-lns" and args.llm_neighborhoods:
        response_metadata = read_object(Path(args.llm_neighborhoods)).get("_call")
        if isinstance(response_metadata, dict):
            recorded_latency = response_metadata.get("wall_seconds")
            recorded_cost = response_metadata.get("reported_cost_usd")
            if llm_latency == 0 and isinstance(recorded_latency, (int, float)):
                llm_latency = float(recorded_latency)
            if llm_cost is None and isinstance(recorded_cost, (int, float)):
                llm_cost = float(recorded_cost)
    # For an externally generated LLM response, shift the experiment clock so
    # its measured call latency consumes the same end-to-end deadline.  The
    # initial incumbent is still available at time zero.
    experiment_started = time.monotonic() - (
        llm_latency if args.mode == "llm-lns" else 0.0
    )
    source = Path(args.data_root) / (
        args.instance if args.instance.endswith(".txt") else f"{args.instance}.txt"
    )
    if not source.exists():
        raise ValueError(f"missing instance: {source}")
    instance = load_sparse_instance(source)
    incumbent_data = read_object(Path(args.incumbent))
    if incumbent_data.get("instance_sha256") not in (
        None,
        instance.metadata["instance_sha256"],
    ):
        raise ValueError("incumbent file does not match the source instance")
    incumbent, incumbent_field = extract_sets(incumbent_data, instance.columns)
    incumbent = verify_full_cover(instance, incumbent)
    initial_weight = cover_weight(instance, incumbent)
    x, _, reduced_cost, lp_value, lp_certified = load_lp_information(
        Path(args.lp_result) if args.lp_result else None, instance
    )
    extra = load_optional_pool(
        Path(args.candidate_pool) if args.candidate_pool else None, instance
    )
    master_pool = (
        list(incumbent)
        if args.mode == "full-highs"
        else build_ranked_master_pool(
            instance, incumbent, x, reduced_cost, extra, args.master_pool_size
        )
    )
    events: list[dict[str, Any]] = [
        {
            "elapsed_seconds": 0.0,
            "weight": initial_weight,
            "source": "initial-incumbent",
            "set_count": len(incumbent),
            "sets_one_based": [column + 1 for column in incumbent],
        }
    ]
    result: dict[str, Any] = {
        "algorithm": ALGORITHM,
        "mode": args.mode,
        "instance": instance.name,
        "source": str(source.resolve()),
        "instance_sha256": instance.metadata["instance_sha256"],
        "rows": instance.rows,
        "columns": instance.columns,
        "deadline_seconds": args.deadline,
        "llm_latency_seconds_counted": (
            llm_latency if args.mode == "llm-lns" else 0.0
        ),
        "llm_cost_usd": llm_cost if args.mode == "llm-lns" else None,
        "threads": args.threads,
        "incumbent_file": str(Path(args.incumbent).resolve()),
        "incumbent_field": incumbent_field,
        "initial_weight": initial_weight,
        "lp_value": lp_value,
        "lp_certified": lp_certified,
        "literature_reference_2019": REFERENCE_2019.get(instance.name),
        "master_pool_size": len(master_pool),
        "events": events,
        "stages": [],
        "attempts": [],
    }

    if args.prompt_output:
        write_llm_prompt(
            Path(args.prompt_output),
            instance,
            incumbent,
            master_pool,
            reduced_cost,
            args.neighborhood_count,
            args.minimum_destroy_size,
            args.destroy_size,
            args.deadline,
        )
        result["llm_prompt"] = str(Path(args.prompt_output).resolve())

    if args.prepare_only:
        result["best_weight"] = initial_weight
        result["best_sets_one_based"] = [column + 1 for column in incumbent]
        result["elapsed_seconds"] = time.monotonic() - experiment_started
        result["quality_at_cutoffs"] = quality_at_cutoffs(
            events, args.deadline, [30, 120, 300, 600, 1200, 1800, 3600, 7200]
        )
        checkpoint(Path(args.output), result)
        return result

    def remaining_time() -> float:
        return max(0.0, args.deadline - (time.monotonic() - experiment_started))

    def run_lns_stage(
        current: list[int], stage_seconds: float | None = None
    ) -> list[int]:
        neighborhood_base = list(current)
        if args.mode == "llm-lns":
            if not args.llm_neighborhoods:
                raise ValueError("llm-lns requires --llm-neighborhoods")
            groups = parse_llm_neighborhoods(
                Path(args.llm_neighborhoods),
                current,
                args.minimum_destroy_size,
                args.destroy_size,
            )
        else:
            groups = classical_neighborhoods(
                neighborhood_base,
                instance,
                reduced_cost,
                args.neighborhood_count,
                args.destroy_size,
                args.seed,
            )
        stage_started = time.monotonic()
        for number, group in enumerate(groups, start=1):
            remaining = remaining_time()
            if stage_seconds is not None:
                remaining = min(
                    remaining,
                    max(0.0, stage_seconds - (time.monotonic() - stage_started)),
                )
            if remaining <= 0:
                break
            before = cover_weight(instance, neighborhood_base)
            candidate, details = solve_repair(
                instance,
                neighborhood_base,
                group,
                set(master_pool),
                reduced_cost,
                min(args.neighborhood_seconds, remaining),
                args.threads,
                args.repair_pool_size,
            )
            after = cover_weight(instance, candidate)
            improves_base = after < before - 1e-9
            improves_best = after < cover_weight(instance, current) - 1e-9
            attempt = {
                "number": number,
                "elapsed_seconds": time.monotonic() - experiment_started,
                "destroy_sets_one_based": [column + 1 for column in group],
                "before_weight": before,
                "candidate_weight": after,
                "improves_base": improves_base,
                "improves_best": improves_best,
                **details,
            }
            result["attempts"].append(attempt)
            if improves_best:
                current = candidate
                append_event(
                    events,
                    experiment_started,
                    instance,
                    current,
                    "llm-lns" if args.mode == "llm-lns" else "classical-lns",
                    {"attempt": number},
                )
            result["best_weight"] = cover_weight(instance, current)
            result["elapsed_seconds"] = time.monotonic() - experiment_started
            checkpoint(Path(args.output), result)
        return current

    if args.mode == "lns-then-master":
        lns_seconds = max(0.0, args.deadline - args.master_seconds)
        incumbent = run_lns_stage(incumbent, lns_seconds)
        # LNS repair may introduce columns outside the initial ranked pool.
        # Rebuild the pool so that every set in its incumbent is mandatory.
        master_pool = build_ranked_master_pool(
            instance,
            incumbent,
            x,
            reduced_cost,
            extra,
            args.master_pool_size,
        )
        result["master_pool_size_after_lns"] = len(master_pool)
        incumbent, stage = solve_master(
            instance,
            master_pool,
            incumbent,
            remaining_time(),
            args.threads,
            experiment_started,
            events,
            "restricted-master-after-lns",
        )
        result["stages"].append(
            {"name": "restricted-master-after-lns", **stage}
        )
    elif args.mode == "full-highs":
        incumbent, stage = solve_master(
            instance,
            [],
            incumbent,
            remaining_time(),
            args.threads,
            experiment_started,
            events,
            "full-highs",
            full_model=True,
        )
        result["stages"].append({"name": "full-highs", **stage})
    elif args.mode in ("restricted-master", "hybrid"):
        allocated = remaining_time()
        if args.mode == "hybrid":
            allocated = min(allocated, args.master_seconds)
        incumbent, stage = solve_master(
            instance,
            master_pool,
            incumbent,
            allocated,
            args.threads,
            experiment_started,
            events,
            "restricted-master",
        )
        result["stages"].append({"name": "restricted-master", **stage})

    if args.mode in ("classical-lns", "hybrid", "llm-lns") and remaining_time() > 0:
        incumbent = run_lns_stage(incumbent)

    result["best_weight"] = cover_weight(instance, incumbent)
    result["best_sets_one_based"] = [column + 1 for column in incumbent]
    result["elapsed_seconds"] = time.monotonic() - experiment_started
    result["quality_at_cutoffs"] = quality_at_cutoffs(
        events,
        args.deadline,
        [30, 120, 300, 600, 1200, 1800, 3600, 7200],
    )
    if lp_value is not None:
        result["gap_above_lp"] = result["best_weight"] - lp_value
        result["relative_gap_above_lp"] = result["best_weight"] / lp_value - 1.0
    reference = REFERENCE_2019.get(instance.name)
    if reference is not None:
        result["gap_above_literature_reference_2019"] = result["best_weight"] - reference
    checkpoint(Path(args.output), result)
    return result


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("instance")
    parser.add_argument("--data-root", default=str(DATA_ROOT))
    parser.add_argument("--incumbent", required=True)
    parser.add_argument("--lp-result")
    parser.add_argument("--candidate-pool")
    parser.add_argument(
        "--mode",
        choices=(
            "full-highs",
            "restricted-master",
            "classical-lns",
            "hybrid",
            "lns-then-master",
            "llm-lns",
        ),
        default="hybrid",
    )
    parser.add_argument("--deadline", type=float, default=7200.0)
    parser.add_argument("--master-seconds", type=float, default=1200.0)
    parser.add_argument("--master-pool-size", type=int, default=30000)
    parser.add_argument("--repair-pool-size", type=int, default=20000)
    parser.add_argument("--neighborhood-count", type=int, default=40)
    parser.add_argument("--minimum-destroy-size", type=int, default=2)
    parser.add_argument("--destroy-size", type=int, default=12)
    parser.add_argument("--neighborhood-seconds", type=float, default=120.0)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--llm-neighborhoods")
    parser.add_argument(
        "--llm-latency-seconds",
        type=float,
        default=0.0,
        help="measured external call latency counted against an llm-lns deadline",
    )
    parser.add_argument(
        "--llm-cost-usd",
        type=float,
        help="optional external call cost recorded for llm-lns",
    )
    parser.add_argument("--prompt-output")
    parser.add_argument(
        "--prepare-only",
        action="store_true",
        help="verify inputs and write the prompt/metadata without running a search",
    )
    parser.add_argument("--output", required=True)
    parser.add_argument("--restart", action="store_true")
    args = parser.parse_args()
    positive = (
        args.deadline,
        args.master_seconds,
        args.master_pool_size,
        args.repair_pool_size,
        args.neighborhood_count,
        args.minimum_destroy_size,
        args.destroy_size,
        args.neighborhood_seconds,
        args.threads,
    )
    if any(value <= 0 for value in positive):
        parser.error("deadlines, pool sizes, counts, and threads must be positive")
    if args.destroy_size < 2:
        parser.error("--destroy-size must be at least 2")
    if not 2 <= args.minimum_destroy_size <= args.destroy_size:
        parser.error("--minimum-destroy-size must lie between 2 and --destroy-size")
    if args.llm_latency_seconds < 0 or (
        args.llm_cost_usd is not None and args.llm_cost_usd < 0
    ):
        parser.error("LLM latency and cost cannot be negative")
    output = Path(args.output)
    if output.exists() and not args.restart:
        parser.error(f"refusing to overwrite existing result: {output}")
    return args


def main() -> None:
    args = parse_args()
    result = run(args)
    print(
        f"{result['instance']} {result['mode']}: initial={result['initial_weight']:g}, "
        f"best={result['best_weight']:g}, elapsed={result['elapsed_seconds']:.2f}s, "
        f"events={len(result['events'])}; saved {args.output}",
        flush=True,
    )


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError) as error:
        raise SystemExit(f"error: {error}") from error
