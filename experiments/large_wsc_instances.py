#!/usr/bin/env python3
"""Deadline-aware decomposition for large weighted Set Cover instances.

This program implements the first stage of the *Large WSC Instances* study.
It partitions a large OR-Library railway instance with guidance from a
fractional LP solution, solves every induced subproblem with a time-limited
local MILP, exports prompts that ask an LLM to refine the verified local
incumbents, verifies any saved responses, and combines the retained covers.

No LLM is called by this program.  Prompts and a response manifest are written
to the output directory so calls can be made separately under an explicitly
chosen provider, model, effort level, and budget.
"""

from __future__ import annotations

import argparse
import hashlib
import heapq
import json
import math
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import highspy
import numpy as np

from railway_milp_benchmark import DATA_ROOT, checkpoint, load_column_model


ALGORITHM = "lp-guided-large-wsc-decomposition-v1"


@dataclass
class SparseInstance:
    name: str
    source: Path
    costs: np.ndarray
    starts: np.ndarray
    row_indices: np.ndarray
    rows: int
    columns: int
    metadata: dict[str, Any]
    row_starts: np.ndarray
    row_columns: np.ndarray

    def column_rows(self, column: int) -> np.ndarray:
        return self.row_indices[self.starts[column] : self.starts[column + 1]]

    def columns_for_row(self, row: int) -> np.ndarray:
        return self.row_columns[self.row_starts[row] : self.row_starts[row + 1]]


@dataclass(frozen=True)
class LPGuide:
    x: np.ndarray
    support: np.ndarray
    value: float | None
    source: str | None
    certified: bool
    elapsed_seconds: float | None


@dataclass
class Block:
    block_id: int
    rows: list[int]
    seed_column: int
    raw_candidate_count: int = 0
    candidate_pool: list[int] | None = None
    difficulty: float = 0.0
    ilp_seconds: float = 0.0
    llm_seconds: float = 0.0
    local_result: dict[str, Any] | None = None


def load_sparse_instance(path: Path) -> SparseInstance:
    lp, metadata = load_column_model(path)
    starts = np.asarray(lp.a_matrix_.start_, dtype=np.int64)
    row_indices = np.asarray(lp.a_matrix_.index_, dtype=np.int32)
    costs = np.asarray(lp.col_cost_, dtype=np.float64)

    # The source is column-oriented.  Build one compact row-oriented index so
    # block construction and candidate gathering touch every incidence only a
    # constant number of times.  Stable sorting also makes all tie breaking
    # deterministic.
    column_ids = np.repeat(
        np.arange(lp.num_col_, dtype=np.int32), np.diff(starts)
    )
    order = np.argsort(row_indices, kind="stable")
    sorted_rows = row_indices[order]
    row_columns = column_ids[order]
    row_counts = np.bincount(sorted_rows, minlength=lp.num_row_)
    row_starts = np.empty(lp.num_row_ + 1, dtype=np.int64)
    row_starts[0] = 0
    np.cumsum(row_counts, out=row_starts[1:])
    return SparseInstance(
        name=path.stem,
        source=path,
        costs=costs,
        starts=starts,
        row_indices=row_indices,
        rows=lp.num_row_,
        columns=lp.num_col_,
        metadata=metadata,
        row_starts=row_starts,
        row_columns=row_columns,
    )


def load_lp_guide(
    path: Path | None, instance: SparseInstance, tolerance: float
) -> LPGuide:
    x = np.zeros(instance.columns, dtype=np.float64)
    if path is None:
        return LPGuide(
            x=x,
            support=np.empty(0, dtype=np.int64),
            value=None,
            source=None,
            certified=False,
            elapsed_seconds=None,
        )
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("instance_sha256") not in (None, instance.metadata["instance_sha256"]):
        raise ValueError(f"LP guide does not match {instance.name}: {path}")
    raw_support = data.get("support")
    if not isinstance(raw_support, list):
        raise ValueError(f"LP guide has no sparse support: {path}")
    for item in raw_support:
        if not isinstance(item, dict):
            raise ValueError(f"invalid support entry in {path}")
        one_based = item.get("set_one_based")
        value = item.get("x")
        if type(one_based) is not int or not 1 <= one_based <= instance.columns:
            raise ValueError(f"invalid support index in {path}")
        if not isinstance(value, (int, float)) or value < 0:
            raise ValueError(f"invalid support value in {path}")
        x[one_based - 1] = float(value)
    support = np.flatnonzero(x > tolerance)
    value = data.get("restricted_lp_value", data.get("verified_objective"))
    certified = bool(data.get("full_lp_certified", data.get("dual_feasible", False)))
    elapsed = data.get("total_elapsed_seconds")
    return LPGuide(
        x=x,
        support=support,
        value=float(value) if isinstance(value, (int, float)) else None,
        source=str(path.resolve()),
        certified=certified,
        elapsed_seconds=float(elapsed) if isinstance(elapsed, (int, float)) else None,
    )


def candidate_counts_for_rows(
    instance: SparseInstance, rows: Iterable[int]
) -> tuple[np.ndarray, np.ndarray]:
    """Return touched columns and their number of incidences with ``rows``."""
    parts = [instance.columns_for_row(row) for row in rows]
    if not parts:
        return np.empty(0, dtype=np.int64), np.empty(0, dtype=np.int32)
    concatenated = np.concatenate(parts)
    columns, counts = np.unique(concatenated, return_counts=True)
    return columns.astype(np.int64, copy=False), counts.astype(np.int32, copy=False)


def support_incidence(instance: SparseInstance, guide: LPGuide) -> list[list[int]]:
    result: list[list[int]] = [[] for _ in range(instance.rows)]
    for column in guide.support:
        for row in instance.column_rows(int(column)):
            result[int(row)].append(int(column))
    return result


def best_seed_column(
    instance: SparseInstance,
    guide: LPGuide,
    unassigned: np.ndarray,
    fallback_row: int,
) -> int:
    best: tuple[float, float, int] | None = None
    best_column = -1
    for column in guide.support:
        rows = instance.column_rows(int(column))
        gain = int(np.count_nonzero(unassigned[rows]))
        if not gain:
            continue
        score = float(guide.x[column]) * gain / instance.costs[column]
        key = (score, gain / instance.costs[column], -int(column))
        if best is None or key > best:
            best, best_column = key, int(column)
    if best_column >= 0:
        return best_column
    candidates = instance.columns_for_row(fallback_row)
    if candidates.size == 0:
        raise ValueError(f"row {fallback_row + 1} has no candidate set")
    return int(
        min(
            candidates,
            key=lambda column: (
                instance.costs[column]
                / max(1, np.count_nonzero(unassigned[instance.column_rows(int(column))])),
                instance.costs[column],
                int(column),
            ),
        )
    )


def partition_rows(
    instance: SparseInstance,
    guide: LPGuide,
    max_block_rows: int,
    max_raw_candidates: int,
) -> list[Block]:
    """LP-guided region growing with deterministic capacity checks."""
    unassigned = np.ones(instance.rows, dtype=np.bool_)
    support_by_row = support_incidence(instance, guide)
    blocks: list[Block] = []

    while np.any(unassigned):
        fallback_row = int(np.flatnonzero(unassigned)[0])
        seed = best_seed_column(instance, guide, unassigned, fallback_row)
        seed_rows = [
            int(row) for row in instance.column_rows(seed) if unassigned[int(row)]
        ]
        if not seed_rows:
            seed_rows = [fallback_row]
        seed_rows = seed_rows[:max_block_rows]

        chosen: list[int] = []
        block_columns: set[int] = set()
        affinity = np.zeros(instance.rows, dtype=np.float64)
        heap: list[tuple[float, int]] = []

        def add_row(row: int, force: bool = False) -> bool:
            nonlocal block_columns
            if not unassigned[row] or row in chosen:
                return False
            row_columns = set(map(int, instance.columns_for_row(row)))
            added_columns = row_columns - block_columns
            if not force and len(block_columns) + len(added_columns) > max_raw_candidates:
                return False
            chosen.append(row)
            block_columns.update(added_columns)
            for column in support_by_row[row]:
                contribution = guide.x[column] / instance.costs[column]
                for neighbor in instance.column_rows(column):
                    neighbor = int(neighbor)
                    if unassigned[neighbor] and neighbor not in chosen:
                        affinity[neighbor] += contribution
                        heapq.heappush(heap, (-affinity[neighbor], neighbor))
            return True

        # A single row can itself exceed the raw-candidate target.  Force the
        # first row so every element remains assigned, and record the overflow.
        add_row(seed_rows[0], force=True)
        for row in seed_rows[1:]:
            if len(chosen) >= max_block_rows:
                break
            add_row(row)

        while len(chosen) < max_block_rows and heap:
            negative_score, row = heapq.heappop(heap)
            if not unassigned[row] or row in chosen:
                continue
            if not math.isclose(-negative_score, affinity[row], rel_tol=1e-12, abs_tol=1e-12):
                continue
            add_row(row)

        for row in chosen:
            unassigned[row] = False
        blocks.append(
            Block(
                block_id=len(blocks) + 1,
                rows=sorted(chosen),
                seed_column=seed,
                raw_candidate_count=len(block_columns),
            )
        )
    return blocks


def rank_and_cap_candidates(
    instance: SparseInstance,
    guide: LPGuide,
    block: Block,
    maximum: int,
) -> list[int]:
    columns, gains = candidate_counts_for_rows(instance, block.rows)
    if columns.size == 0:
        raise ValueError(f"block {block.block_id} has no candidate sets")
    lp_values = guide.x[columns]
    order = sorted(
        range(columns.size),
        key=lambda offset: (
            -int(lp_values[offset] > 0),
            -float(lp_values[offset]),
            -float(gains[offset] / instance.costs[columns[offset]]),
            float(instance.costs[columns[offset]]),
            int(columns[offset]),
        ),
    )
    selected = [int(columns[offset]) for offset in order[:maximum]]

    # Ensure that every target row retains at least one candidate even when a
    # very large raw pool is capped.
    selected_set = set(selected)
    for row in block.rows:
        if any(int(column) in selected_set for column in instance.columns_for_row(row)):
            continue
        candidates = instance.columns_for_row(row)
        best = min(
            map(int, candidates),
            key=lambda column: (
                -guide.x[column],
                instance.costs[column]
                / max(1, np.count_nonzero(np.isin(instance.column_rows(column), block.rows))),
                instance.costs[column],
                column,
            ),
        )
        selected.append(best)
        selected_set.add(best)
    return sorted(selected_set)


def target_coverage_counts(
    instance: SparseInstance, target_rows: list[int], columns: Iterable[int]
) -> np.ndarray:
    row_to_local = np.full(instance.rows, -1, dtype=np.int32)
    row_to_local[target_rows] = np.arange(len(target_rows), dtype=np.int32)
    coverage = np.zeros(len(target_rows), dtype=np.int32)
    for column in columns:
        local = row_to_local[instance.column_rows(int(column))]
        local = local[local >= 0]
        coverage[local] += 1
    return coverage


def reverse_delete(
    instance: SparseInstance, target_rows: list[int], columns: Iterable[int]
) -> list[int]:
    kept = set(map(int, columns))
    coverage = target_coverage_counts(instance, target_rows, kept)
    row_to_local = np.full(instance.rows, -1, dtype=np.int32)
    row_to_local[target_rows] = np.arange(len(target_rows), dtype=np.int32)
    for column in sorted(kept, key=lambda item: (-instance.costs[item], -item)):
        local = row_to_local[instance.column_rows(column)]
        local = local[local >= 0]
        if local.size and np.all(coverage[local] >= 2):
            coverage[local] -= 1
            kept.remove(column)
    if np.any(coverage < 1):
        raise AssertionError("reverse deletion destroyed coverage")
    return sorted(kept)


def greedy_cover(
    instance: SparseInstance, target_rows: list[int], pool: list[int]
) -> list[int]:
    target = np.zeros(instance.rows, dtype=np.bool_)
    target[target_rows] = True
    uncovered = target.copy()
    chosen: list[int] = []
    heap: list[tuple[float, float, int, int]] = []
    for column in pool:
        gain = int(np.count_nonzero(target[instance.column_rows(column)]))
        if gain:
            heap.append(
                (
                    instance.costs[column] / gain,
                    instance.costs[column],
                    column,
                    gain,
                )
            )
    heapq.heapify(heap)
    while np.any(uncovered):
        best_column = -1
        while heap:
            _, cost, column, recorded_gain = heapq.heappop(heap)
            gain = int(np.count_nonzero(uncovered[instance.column_rows(column)]))
            if not gain:
                continue
            if gain != recorded_gain:
                heapq.heappush(heap, (cost / gain, cost, column, gain))
                continue
            best_column = column
            break
        if best_column < 0:
            missing = np.flatnonzero(uncovered)[:10] + 1
            raise ValueError(f"candidate cap left rows uncovered: {missing.tolist()}")
        chosen.append(best_column)
        uncovered[instance.column_rows(best_column)] = False
        uncovered &= target
    return reverse_delete(instance, target_rows, chosen)


def full_weighted_greedy(instance: SparseInstance) -> tuple[list[int], float]:
    """Compute deterministic weighted greedy without materializing set masks."""
    started = time.monotonic()
    uncovered = np.ones(instance.rows, dtype=np.bool_)
    heap: list[tuple[float, float, int, int]] = []
    cardinalities = np.diff(instance.starts)
    for column, gain in enumerate(cardinalities):
        gain = int(gain)
        if gain:
            heap.append(
                (
                    instance.costs[column] / gain,
                    instance.costs[column],
                    column,
                    gain,
                )
            )
    heapq.heapify(heap)
    chosen: list[int] = []
    remaining = instance.rows
    while remaining:
        selected = -1
        while heap:
            _, cost, column, recorded_gain = heapq.heappop(heap)
            gain = int(np.count_nonzero(uncovered[instance.column_rows(column)]))
            if gain == 0:
                continue
            if gain != recorded_gain:
                heapq.heappush(heap, (cost / gain, cost, column, gain))
                continue
            selected = column
            break
        if selected < 0:
            missing = (np.flatnonzero(uncovered)[:10] + 1).tolist()
            raise ValueError(f"full instance is infeasible; uncovered rows include {missing}")
        chosen.append(selected)
        rows = instance.column_rows(selected)
        newly = rows[uncovered[rows]]
        uncovered[newly] = False
        remaining -= int(newly.size)
    return reverse_delete(instance, list(range(instance.rows)), chosen), time.monotonic() - started


def build_local_lp(
    instance: SparseInstance, target_rows: list[int], pool: list[int]
) -> highspy.HighsLp:
    row_to_local = np.full(instance.rows, -1, dtype=np.int32)
    row_to_local[target_rows] = np.arange(len(target_rows), dtype=np.int32)
    starts = np.empty(len(pool) + 1, dtype=np.int64)
    starts[0] = 0
    pieces: list[np.ndarray] = []
    for offset, column in enumerate(pool):
        local = row_to_local[instance.column_rows(column)]
        local = local[local >= 0]
        pieces.append(local.astype(np.int32, copy=False))
        starts[offset + 1] = starts[offset] + local.size
    indices = np.concatenate(pieces) if pieces else np.empty(0, dtype=np.int32)
    lp = highspy.HighsLp()
    lp.num_col_ = len(pool)
    lp.num_row_ = len(target_rows)
    lp.col_cost_ = instance.costs[pool]
    lp.col_lower_ = np.zeros(len(pool), dtype=np.float64)
    lp.col_upper_ = np.ones(len(pool), dtype=np.float64)
    lp.row_lower_ = np.ones(len(target_rows), dtype=np.float64)
    lp.row_upper_ = np.full(len(target_rows), highspy.kHighsInf, dtype=np.float64)
    lp.integrality_ = [highspy.HighsVarType.kInteger] * len(pool)
    lp.a_matrix_.format_ = highspy.MatrixFormat.kColwise
    lp.a_matrix_.num_col_ = len(pool)
    lp.a_matrix_.num_row_ = len(target_rows)
    lp.a_matrix_.start_ = starts
    lp.a_matrix_.index_ = indices
    lp.a_matrix_.value_ = np.ones(indices.size, dtype=np.float64)
    return lp


def solve_block(
    instance: SparseInstance,
    block: Block,
    time_limit: float,
    threads: int,
) -> dict[str, Any]:
    assert block.candidate_pool is not None
    greedy = greedy_cover(instance, block.rows, block.candidate_pool)
    greedy_weight = float(instance.costs[greedy].sum())
    lp = build_local_lp(instance, block.rows, block.candidate_pool)
    highs = highspy.Highs()
    highs.setOptionValue("time_limit", max(0.01, time_limit))
    highs.setOptionValue("threads", threads)
    highs.setOptionValue("output_flag", False)
    if highs.passModel(lp) != highspy.HighsStatus.kOk:
        raise RuntimeError(f"HiGHS rejected block {block.block_id}")
    started = time.monotonic()
    status = highs.run()
    elapsed = time.monotonic() - started
    solution = highs.getSolution()
    info = highs.getInfo()
    solver_columns: list[int] = []
    if solution.value_valid:
        selected_offsets = np.flatnonzero(np.asarray(solution.col_value) > 0.5)
        solver_columns = [block.candidate_pool[int(offset)] for offset in selected_offsets]
        solver_columns = reverse_delete(instance, block.rows, solver_columns)
    solver_weight = (
        float(instance.costs[solver_columns].sum()) if solver_columns else None
    )
    incumbent = greedy
    source = "weighted-greedy-rd"
    if solver_weight is not None and solver_weight < greedy_weight:
        incumbent, source = solver_columns, "highs-rd"
    return {
        "block": block.block_id,
        "target_rows_one_based": [row + 1 for row in block.rows],
        "candidate_pool_size": len(block.candidate_pool),
        "all_intersecting_candidates": block.raw_candidate_count,
        "time_limit_seconds": time_limit,
        "solve_seconds": elapsed,
        "highs_status": str(status),
        "model_status": highs.modelStatusToString(highs.getModelStatus()),
        "dual_bound": float(info.mip_dual_bound) if math.isfinite(info.mip_dual_bound) else None,
        "greedy_weight": greedy_weight,
        "solver_weight": solver_weight,
        "incumbent_source": source,
        "incumbent_weight": float(instance.costs[incumbent].sum()),
        "incumbent_sets_one_based": [column + 1 for column in incumbent],
        "incumbent_covers_target": bool(
            np.all(target_coverage_counts(instance, block.rows, incumbent) >= 1)
        ),
    }


def allocate_deadline(
    blocks: list[Block],
    total: float,
    partition_reserve: float,
    global_reserve: float,
    llm_fraction: float,
    minimum_per_stage: float,
) -> None:
    available = total - partition_reserve - global_reserve
    minimum_required = 2.0 * minimum_per_stage * len(blocks)
    if available < minimum_required:
        raise ValueError(
            f"deadline leaves {available:g}s for {len(blocks)} blocks, but "
            f"the requested stage minima require {minimum_required:g}s"
        )
    for block in blocks:
        block.difficulty = max(
            1.0,
            len(block.rows) * math.log2(2.0 + max(1, block.raw_candidate_count)),
        )
    weights = np.asarray([block.difficulty for block in blocks], dtype=np.float64)
    weights /= weights.sum()
    discretionary = available - minimum_required
    for block, share in zip(blocks, weights):
        block_total = 2.0 * minimum_per_stage + discretionary * float(share)
        block.llm_seconds = minimum_per_stage + (
            block_total - 2.0 * minimum_per_stage
        ) * llm_fraction
        block.ilp_seconds = block_total - block.llm_seconds


def serialize_prompt(
    instance: SparseInstance,
    guide: LPGuide,
    block: Block,
    prompt_candidate_cap: int,
    prompt_token_budget: int,
    characters_per_token: float,
) -> tuple[str, list[int], int]:
    assert block.candidate_pool is not None and block.local_result is not None
    incumbent = [index - 1 for index in block.local_result["incumbent_sets_one_based"]]
    incumbent_set = set(incumbent)
    target_set = set(block.rows)

    def target_gain(column: int) -> int:
        return sum(int(row) in target_set for row in instance.column_rows(column))

    optional = [column for column in block.candidate_pool if column not in incumbent_set]
    optional.sort(
        key=lambda column: (
            -int(guide.x[column] > 0),
            -guide.x[column],
            -target_gain(column) / instance.costs[column],
            instance.costs[column],
            column,
        )
    )
    optional = optional[: max(0, prompt_candidate_cap - len(incumbent))]
    header = (
        "Refine a verified solution to one subinstance of a weighted Set Cover instance.\n"
        f"Target universe elements: {','.join(str(row + 1) for row in block.rows)}.\n"
        f"The incumbent marked 1 covers every target element and has weight "
        f"{block.local_result['incumbent_weight']:g}. Return a cover using only listed "
        "original candidate-set indices and having smaller total weight. Coverage outside "
        "the target is useful for the later global merge but is not required here.\n"
        "Format: index|weight|incumbent|LP-x|target-elements|other-elements.\n"
        "Return ONLY JSON as {\"sets\":[12,47]}; return {\"sets\":[]} if no "
        "strict improvement is found.\n"
    )

    def render(columns: list[int]) -> tuple[str, int]:
        lines = [header]
        for column in sorted(columns):
            rows = instance.column_rows(column)
            target = [int(row) + 1 for row in rows if int(row) in target_set]
            other = [int(row) + 1 for row in rows if int(row) not in target_set]
            lines.append(
                f"{column + 1}|{instance.costs[column]:g}|{int(column in incumbent_set)}|"
                f"{guide.x[column]:.6g}|{','.join(map(str, target))}|"
                f"{','.join(map(str, other))}"
            )
        prompt = "\n".join(lines)
        return prompt, math.ceil(len(prompt) / characters_per_token)

    mandatory = sorted(incumbent_set)
    prompt, tokens = render(mandatory)
    if tokens > prompt_token_budget:
        raise ValueError(
            f"block {block.block_id} incumbent alone exceeds the prompt budget"
        )
    low, high = 0, len(optional)
    chosen = mandatory
    while low <= high:
        middle = (low + high) // 2
        trial = mandatory + optional[:middle]
        trial_prompt, trial_tokens = render(trial)
        if trial_tokens <= prompt_token_budget:
            chosen, prompt, tokens = trial, trial_prompt, trial_tokens
            low = middle + 1
        else:
            high = middle - 1
    return prompt, sorted(set(chosen)), tokens


def parse_response(path: Path, maximum_index: int) -> list[int] | None:
    text = path.read_text(encoding="utf-8")
    first, last = text.find("{"), text.rfind("}")
    if 0 <= first < last:
        text = text[first : last + 1]
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    raw = data.get("sets") if isinstance(data, dict) else None
    if not isinstance(raw, list) or any(type(value) is not int for value in raw):
        return None
    result = sorted(set(value - 1 for value in raw))
    if any(value < 0 or value >= maximum_index for value in result):
        return None
    return result


def load_global_incumbent(
    path: Path, instance: SparseInstance
) -> tuple[list[int], float, str]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("instance_sha256") not in (None, instance.metadata["instance_sha256"]):
        raise ValueError(f"global incumbent does not match {instance.name}: {path}")
    fields = (
        "returned_sets_one_based",
        "incumbent_sets_one_based",
        "local_optimum_sets_one_based",
        "selected_sets_one_based",
        "best_baseline_sets_one_based",
    )
    field = next((name for name in fields if isinstance(data.get(name), list)), None)
    if field is None:
        raise ValueError(f"global incumbent has no recognized set list: {path}")
    raw = data[field]
    if any(type(value) is not int or not 1 <= value <= instance.columns for value in raw):
        raise ValueError(f"global incumbent has an invalid set index: {path}")
    columns = sorted(set(value - 1 for value in raw))
    if np.any(
        target_coverage_counts(instance, list(range(instance.rows)), columns) < 1
    ):
        raise ValueError(f"global incumbent does not cover the universe: {path}")
    columns = reverse_delete(instance, list(range(instance.rows)), columns)
    return columns, float(instance.costs[columns].sum()), field


def verify_response(
    instance: SparseInstance,
    block: Block,
    allowed: list[int],
    response_path: Path,
) -> dict[str, Any]:
    assert block.local_result is not None
    proposal = parse_response(response_path, instance.columns)
    if proposal is None:
        return {"present": True, "valid_json": False, "accepted": False}
    allowed_set = set(allowed)
    in_pool = set(proposal).issubset(allowed_set)
    covers = bool(proposal) and bool(
        np.all(target_coverage_counts(instance, block.rows, proposal) >= 1)
    )
    weight = float(instance.costs[proposal].sum()) if proposal else 0.0
    accepted = (
        in_pool
        and covers
        and weight < float(block.local_result["incumbent_weight"])
    )
    if accepted:
        proposal = reverse_delete(instance, block.rows, proposal)
        weight = float(instance.costs[proposal].sum())
    return {
        "present": True,
        "valid_json": True,
        "uses_only_prompt_candidates": in_pool,
        "covers_target": covers,
        "weight": weight,
        "accepted": accepted,
        "sets_one_based": [column + 1 for column in proposal],
    }


def split_penalty(
    instance: SparseInstance, guide: LPGuide, blocks: list[Block]
) -> float:
    assignment = np.empty(instance.rows, dtype=np.int32)
    for block in blocks:
        assignment[block.rows] = block.block_id
    penalty = 0.0
    for column in guide.support:
        touched = np.unique(assignment[instance.column_rows(int(column))]).size
        penalty += (
            max(0, int(touched) - 1)
            * instance.costs[column]
            * guide.x[column]
        )
    return float(penalty)


def write_partition_refinement_prompt(
    path: Path,
    instance: SparseInstance,
    guide: LPGuide,
    blocks: list[Block],
    max_block_rows: int,
    max_raw_candidates: int,
    max_crossing_sets: int,
) -> None:
    assignments = [0] * instance.rows
    for block in blocks:
        for row in block.rows:
            assignments[row] = block.block_id
    cut_sets: list[tuple[float, int, list[int], list[int]]] = []
    for column in guide.support:
        rows = [int(row) for row in instance.column_rows(int(column))]
        touched = sorted(set(assignments[row] for row in rows))
        if len(touched) > 1:
            importance = float(instance.costs[column] * guide.x[column])
            cut_sets.append((importance, int(column), rows, touched))
    cut_sets.sort(reverse=True)
    lines = [
        "Refine this partition of a large weighted Set Cover universe.",
        "Move elements between existing blocks to reduce the splitting of important LP-supported candidate sets.",
        f"Every block may contain at most {max_block_rows} elements. Do not create or delete blocks.",
        f"A block should contain at most {max_raw_candidates:,} intersecting candidate sets; blocks already above that limit cannot accept additional elements.",
        "Block summaries (block|elements|intersecting-candidate-sets):",
        *(
            f"{block.block_id}|{len(block.rows)}|{block.raw_candidate_count}"
            for block in blocks
        ),
        "Return ONLY JSON as {\"moves\":[{\"element\":12,\"from\":3,\"to\":7}]}; return an empty moves list if no improvement is clear.",
        "Assignments (element:block):",
        ",".join(f"{row + 1}:{assignments[row]}" for row in range(instance.rows)),
        "Most important split LP-supported sets (set|weight*x|blocks|elements):",
    ]
    for importance, column, rows, touched in cut_sets[:max_crossing_sets]:
        lines.append(
            f"{column + 1}|{importance:.6g}|{','.join(map(str, touched))}|"
            f"{','.join(str(row + 1) for row in rows)}"
        )
    path.write_text("\n".join(lines), encoding="utf-8")


def apply_partition_refinement(
    path: Path,
    instance: SparseInstance,
    guide: LPGuide,
    blocks: list[Block],
    max_block_rows: int,
    max_raw_candidates: int,
) -> tuple[list[Block], dict[str, Any]]:
    """Retain the best feasible, score-improving subset of proposed moves."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        return blocks, {"accepted": False, "reason": f"invalid JSON: {error}"}
    moves = data.get("moves") if isinstance(data, dict) else None
    if not isinstance(moves, list):
        return blocks, {"accepted": False, "reason": "missing moves list"}
    original_assignment = np.empty(instance.rows, dtype=np.int32)
    for block in blocks:
        original_assignment[block.rows] = block.block_id
    seen: set[int] = set()
    normalized: list[tuple[int, int, int]] = []
    for move in moves:
        if not isinstance(move, dict):
            return blocks, {"accepted": False, "reason": "a move is not an object"}
        element, source, target = move.get("element"), move.get("from"), move.get("to")
        if any(type(value) is not int for value in (element, source, target)):
            return blocks, {"accepted": False, "reason": "move fields must be integers"}
        row = element - 1
        if not 0 <= row < instance.rows or not 1 <= target <= len(blocks):
            return blocks, {"accepted": False, "reason": "move index is out of range"}
        if row in seen or int(original_assignment[row]) != source:
            return blocks, {"accepted": False, "reason": "duplicate or stale move"}
        seen.add(row)
        normalized.append((row, source, target))
    if not moves:
        return blocks, {"accepted": False, "reason": "no proposed moves"}
    old_score = split_penalty(instance, guide, blocks)

    # Score subsets of atomic move groups. Reciprocal moves between the same
    # two blocks form one group, preserving swaps proposed to satisfy block
    # capacities. Only LP-support columns containing a moved element can
    # change their contribution, so compute exact incremental deltas.
    groups_by_pair: dict[tuple[int, int], int] = {}
    for offset, (_, source, target) in enumerate(normalized):
        pair = tuple(sorted((source, target)))
        groups_by_pair[pair] = groups_by_pair.get(pair, 0) | (1 << offset)
    move_groups = list(groups_by_pair.values())
    if len(move_groups) > 16:
        move_masks = [(1 << len(normalized)) - 1]
    else:
        move_masks = []
        for group_mask in range(1, 1 << len(move_groups)):
            move_mask = 0
            for offset, group in enumerate(move_groups):
                if group_mask >> offset & 1:
                    move_mask |= group
            move_masks.append(move_mask)

    support_by_row = support_incidence(instance, guide)
    affected_columns = sorted(
        {
            column
            for row, _, _ in normalized
            for column in support_by_row[row]
        }
    )
    column_changes: dict[int, list[tuple[int, int, int]]] = {
        column: [] for column in affected_columns
    }
    for offset, (row, source, target) in enumerate(normalized):
        for column in support_by_row[row]:
            column_changes[column].append((offset, source, target))
    base_counts: dict[int, dict[int, int]] = {}
    base_touched: dict[int, int] = {}
    for column in affected_columns:
        values, counts = np.unique(
            original_assignment[instance.column_rows(column)],
            return_counts=True,
        )
        base_counts[column] = {
            int(value): int(count) for value, count in zip(values, counts)
        }
        base_touched[column] = len(values)
    scored_masks: list[tuple[float, int]] = []
    for mask in move_masks:
        score = old_score
        for column in affected_columns:
            counts = base_counts[column].copy()
            changed = False
            for offset, source, target in column_changes[column]:
                if mask >> offset & 1:
                    counts[source] -= 1
                    counts[target] = counts.get(target, 0) + 1
                    changed = True
            if changed:
                touched = sum(value > 0 for value in counts.values())
                score += (
                    touched - base_touched[column]
                ) * instance.costs[column] * guide.x[column]
        if score < old_score - 1e-9:
            scored_masks.append((float(score), mask))
    scored_masks.sort()
    candidate_masks = [mask for _, mask in scored_masks]

    accepted: tuple[list[Block], float, int] | None = None
    rejection_counts = {
        "empty_block": 0,
        "element_cap": 0,
        "candidate_cap": 0,
    }
    for mask in candidate_masks:
        assignment = original_assignment.copy()
        affected_blocks: set[int] = set()
        for offset, (row, _, target) in enumerate(normalized):
            if mask >> offset & 1:
                affected_blocks.add(int(assignment[row]))
                affected_blocks.add(target)
                assignment[row] = target
        feasible = True
        affected_rows: dict[int, list[int]] = {}
        affected_counts: dict[int, int] = {}
        for block_id in affected_blocks:
            rows = np.flatnonzero(assignment == block_id).astype(int).tolist()
            if not rows:
                rejection_counts["empty_block"] += 1
                feasible = False
                break
            if len(rows) > max_block_rows:
                rejection_counts["element_cap"] += 1
                feasible = False
                break
            columns, _ = candidate_counts_for_rows(instance, rows)
            unavoidable = max(len(instance.columns_for_row(row)) for row in rows)
            permitted = max(max_raw_candidates, unavoidable)
            if columns.size > permitted:
                rejection_counts["candidate_cap"] += 1
                feasible = False
                break
            affected_rows[block_id] = rows
            affected_counts[block_id] = int(columns.size)
        if feasible:
            refined = [
                Block(
                    block_id=old.block_id,
                    rows=affected_rows.get(old.block_id, list(old.rows)),
                    seed_column=old.seed_column,
                    raw_candidate_count=affected_counts.get(
                        old.block_id, old.raw_candidate_count
                    ),
                )
                for old in blocks
            ]
            accepted = (refined, split_penalty(instance, guide, refined), mask)
            break

    if accepted is None:
        return blocks, {
            "accepted": False,
            "reason": "no feasible subset reduced the LP-weighted split penalty",
            "old_score": old_score,
            "proposed_move_count": len(normalized),
            "rejection_counts": rejection_counts,
        }
    refined, new_score, mask = accepted
    accepted_moves = [
        moves[offset] for offset in range(len(normalized)) if mask >> offset & 1
    ]
    return refined, {
        "accepted": True,
        "proposed_move_count": len(moves),
        "accepted_move_count": len(accepted_moves),
        "accepted_moves": accepted_moves,
        "old_score": old_score,
        "new_score": new_score,
        "rejection_counts_before_acceptance": rejection_counts,
        "response": str(path.resolve()),
    }


def markdown_report(result: dict[str, Any]) -> str:
    lines = [
        f"# AI-Augmented Computation for Large WSC Instances: {result['instance']}",
        "",
        f"- Universe elements: {result['rows']:,}",
        f"- Candidate sets: {result['columns']:,}",
        f"- Blocks: {result['block_count']:,}",
        f"- LP guide: {result.get('lp_guide') or 'none'}",
        f"- LP guide certified: {result['lp_guide_certified']}",
        f"- LP-weighted split penalty: {result['lp_split_penalty']:.6g}",
        f"- Total deadline: {result['deadline']['total_seconds']:g} seconds",
        "",
        "| Block | Elements | Raw candidates | Retained candidates | ILP budget | LLM budget | Local weight | Source |",
        "|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for block in result["blocks"]:
        local = block.get("local_result") or {}
        lines.append(
            f"| {block['block_id']} | {len(block['rows_one_based'])} | "
            f"{block['raw_candidate_count']:,} | {block.get('candidate_pool_size', 0):,} | "
            f"{block['ilp_seconds']:.1f}s | {block['llm_seconds']:.1f}s | "
            f"{local.get('incumbent_weight', '—')} | {local.get('incumbent_source', '—')} |"
        )
    if "combined" in result:
        combined = result["combined"]
        lines.extend(
            [
                "",
                "## Combined verified cover",
                "",
                f"- Weight before global reverse deletion: {combined['weight_before_rd']:g}",
                f"- Weight after global reverse deletion: {combined['weight_after_rd']:g}",
                f"- Selected sets after reverse deletion: {combined['set_count_after_rd']:,}",
                f"- Covers the full universe: {combined['covers_universe']}",
                f"- Accepted LLM refinements: {combined['accepted_llm_refinements']}",
                f"- Global WG-RD baseline weight: {combined['global_wg_rd_weight']:g}",
                f"- Returned weight: {combined['returned_weight']:g}",
                f"- Returned source: {combined['returned_source']}",
            ]
        )
    return "\n".join(lines) + "\n"


def run(args: argparse.Namespace) -> None:
    source = Path(args.data_root) / (
        args.instance if args.instance.endswith(".txt") else f"{args.instance}.txt"
    )
    if not source.exists():
        raise ValueError(f"missing instance: {source}")
    output_dir = Path(args.output_dir) / source.stem
    output_dir.mkdir(parents=True, exist_ok=True)
    print(f"Loading sparse instance {source.stem}", flush=True)
    instance = load_sparse_instance(source)
    guide = load_lp_guide(
        Path(args.lp_result) if args.lp_result else None,
        instance,
        args.lp_support_tolerance,
    )
    if not guide.certified:
        raise ValueError(
            "the decomposition requires an LP result certified optimal for the full instance"
        )
    print(
        f"Partitioning {instance.rows:,} elements and {instance.columns:,} sets "
        f"using {guide.support.size:,} LP-support sets",
        flush=True,
    )
    blocks = partition_rows(
        instance, guide, args.max_block_elements, args.max_raw_candidates
    )
    partition_prompt = output_dir / "partition_refinement_prompt.txt"
    write_partition_refinement_prompt(
        partition_prompt,
        instance,
        guide,
        blocks,
        args.max_block_elements,
        args.max_raw_candidates,
        args.max_partition_crossing_sets,
    )
    partition_refinement: dict[str, Any] = {
        "accepted": False,
        "reason": "no response supplied",
    }
    if args.partition_response:
        blocks, partition_refinement = apply_partition_refinement(
            Path(args.partition_response),
            instance,
            guide,
            blocks,
            args.max_block_elements,
            args.max_raw_candidates,
        )
        print(
            "Partition refinement: "
            + ("accepted" if partition_refinement["accepted"] else partition_refinement["reason"]),
            flush=True,
        )
    lp_seconds = guide.elapsed_seconds or 0.0
    remaining_deadline = args.total_deadline - lp_seconds
    if remaining_deadline <= 0:
        raise ValueError("the certified full-LP solve exhausted the total deadline")
    allocate_deadline(
        blocks,
        remaining_deadline,
        args.partition_reserve,
        args.global_reserve,
        args.llm_fraction,
        args.minimum_stage_seconds,
    )
    for block in blocks:
        block.candidate_pool = rank_and_cap_candidates(
            instance, guide, block, args.max_local_candidates
        )

    pool_arrays = {
        f"block_{block.block_id:04d}": np.asarray(
            [column + 1 for column in (block.candidate_pool or [])],
            dtype=np.int32,
        )
        for block in blocks
    }
    pools_path = output_dir / "candidate_pools.npz"
    np.savez_compressed(pools_path, **pool_arrays)

    plan: dict[str, Any] = {
        "algorithm": ALGORITHM,
        "instance": instance.name,
        "source": str(instance.source.resolve()),
        "instance_sha256": instance.metadata["instance_sha256"],
        "rows": instance.rows,
        "columns": instance.columns,
        "nonzeros": instance.metadata["nonzeros"],
        "lp_guide": guide.source,
        "lp_value": guide.value,
        "lp_guide_certified": guide.certified,
        "lp_support_count": int(guide.support.size),
        "block_count": len(blocks),
        "lp_split_penalty": split_penalty(instance, guide, blocks),
        "partition_refinement": partition_refinement,
        "deadline": {
            "total_seconds": args.total_deadline,
            "full_lp_seconds": lp_seconds,
            "post_lp_seconds": remaining_deadline,
            "partition_reserve_seconds": args.partition_reserve,
            "global_reserve_seconds": args.global_reserve,
            "llm_fraction_of_block_discretionary_time": args.llm_fraction,
        },
        "blocks": [
            {
                "block_id": block.block_id,
                "rows_one_based": [row + 1 for row in block.rows],
                "seed_set_one_based": block.seed_column + 1,
                "raw_candidate_count": block.raw_candidate_count,
                "candidate_pool_size": len(block.candidate_pool or []),
                "candidate_pool_archive": str(pools_path.resolve()),
                "candidate_pool_key": f"block_{block.block_id:04d}",
                "candidate_pool_sha256": hashlib.sha256(
                    pool_arrays[f"block_{block.block_id:04d}"].tobytes()
                ).hexdigest(),
                "difficulty": block.difficulty,
                "ilp_seconds": block.ilp_seconds,
                "llm_seconds": block.llm_seconds,
            }
            for block in blocks
        ],
    }
    checkpoint(output_dir / "plan.json", plan)
    if args.plan_only:
        (output_dir / "report.md").write_text(markdown_report(plan), encoding="utf-8")
        print(f"Wrote plan for {len(blocks)} blocks to {output_dir}")
        return

    prompts_dir = output_dir / "prompts"
    local_results_dir = output_dir / "local_results"
    responses_dir = Path(args.responses_dir) if args.responses_dir else output_dir / "responses"
    prompts_dir.mkdir(parents=True, exist_ok=True)
    local_results_dir.mkdir(parents=True, exist_ok=True)
    responses_dir.mkdir(parents=True, exist_ok=True)
    reuse_local_results_dir = None
    if args.reuse_local_results_from:
        reuse_root = Path(args.reuse_local_results_from)
        instance_root = reuse_root / source.stem
        reuse_local_results_dir = (
            instance_root / "local_results"
            if (instance_root / "local_results").exists()
            else reuse_root / "local_results"
            if (reuse_root / "local_results").exists()
            else reuse_root
        )
    retained: set[int] = set()
    accepted_count = 0
    for block in blocks:
        print(
            f"Block {block.block_id}/{len(blocks)}: rows={len(block.rows)}, "
            f"pool={len(block.candidate_pool or []):,}, ILP={block.ilp_seconds:.1f}s",
            flush=True,
        )
        pool_hash = hashlib.sha256(
            np.asarray(block.candidate_pool, dtype=np.int32).tobytes()
        ).hexdigest()
        local_result_path = local_results_dir / f"block_{block.block_id:04d}.json"
        reused_result_path = (
            reuse_local_results_dir / f"block_{block.block_id:04d}.json"
            if reuse_local_results_dir is not None
            else None
        )
        if local_result_path.exists() and not args.restart:
            saved = json.loads(local_result_path.read_text(encoding="utf-8"))
            if (
                saved.get("instance_sha256") != instance.metadata["instance_sha256"]
                or saved.get("candidate_pool_sha256") != pool_hash
                or saved.get("target_rows_one_based")
                != [row + 1 for row in block.rows]
            ):
                raise ValueError(
                    f"stale local result {local_result_path}; rerun with --restart"
                )
            block.local_result = saved
        elif reused_result_path is not None and reused_result_path.exists() and not args.restart:
            saved = json.loads(reused_result_path.read_text(encoding="utf-8"))
            if (
                saved.get("instance_sha256") == instance.metadata["instance_sha256"]
                and saved.get("candidate_pool_sha256") == pool_hash
                and saved.get("target_rows_one_based")
                == [row + 1 for row in block.rows]
            ):
                block.local_result = saved
                checkpoint(local_result_path, saved)
            else:
                block.local_result = solve_block(
                    instance, block, block.ilp_seconds, args.threads
                )
                block.local_result.update(
                    instance_sha256=instance.metadata["instance_sha256"],
                    candidate_pool_sha256=pool_hash,
                )
                checkpoint(local_result_path, block.local_result)
        else:
            block.local_result = solve_block(
                instance, block, block.ilp_seconds, args.threads
            )
            block.local_result.update(
                instance_sha256=instance.metadata["instance_sha256"],
                candidate_pool_sha256=pool_hash,
            )
            checkpoint(local_result_path, block.local_result)
        prompt_path = prompts_dir / f"block_{block.block_id:04d}.txt"
        response_path = responses_dir / f"block_{block.block_id:04d}.json"
        llm_eligible = block.local_result["model_status"] != "Optimal"
        if llm_eligible:
            prompt, allowed, estimated_tokens = serialize_prompt(
                instance,
                guide,
                block,
                args.max_prompt_candidates,
                args.prompt_token_budget,
                args.characters_per_token,
            )
            prompt_path.write_text(prompt, encoding="utf-8")
            verification = (
                verify_response(instance, block, allowed, response_path)
                if response_path.exists()
                else {"present": False, "accepted": False}
            )
            block.local_result.update(
                llm_refinement_eligible=True,
                prompt_file=str(prompt_path.resolve()),
                prompt_candidate_count=len(allowed),
                estimated_prompt_tokens=estimated_tokens,
                response_file=str(response_path.resolve()),
                response_verification=verification,
            )
        else:
            verification = {"present": False, "accepted": False}
            block.local_result.update(
                llm_refinement_eligible=False,
                llm_ineligibility_reason=(
                    "HiGHS proved the incumbent optimal over the entire local "
                    "candidate pool; the LLM prompt would contain only a subset "
                    "of that pool"
                ),
                response_verification=verification,
            )
        if verification.get("accepted"):
            chosen = [value - 1 for value in verification["sets_one_based"]]
            accepted_count += 1
        else:
            chosen = [
                value - 1 for value in block.local_result["incumbent_sets_one_based"]
            ]
        retained.update(chosen)
        plan["blocks"][block.block_id - 1]["local_result"] = block.local_result
        checkpoint(output_dir / "result.json", plan)

    before = sorted(retained)
    after = reverse_delete(instance, list(range(instance.rows)), before)
    covers = bool(
        np.all(target_coverage_counts(instance, list(range(instance.rows)), after) >= 1)
    )
    print("Computing full-instance weighted-greedy fallback", flush=True)
    global_wg, global_wg_seconds = full_weighted_greedy(instance)
    decomposed_weight = float(instance.costs[after].sum())
    global_wg_weight = float(instance.costs[global_wg].sum())
    alternatives: list[tuple[float, str, list[int]]] = [
        (decomposed_weight, "decomposed-rd", after),
        (global_wg_weight, "global-wg-rd", global_wg),
    ]
    external_record = None
    if args.global_incumbent:
        external, external_weight, external_field = load_global_incumbent(
            Path(args.global_incumbent), instance
        )
        alternatives.append((external_weight, "supplied-global-incumbent-rd", external))
        external_record = {
            "file": str(Path(args.global_incumbent).resolve()),
            "source_field": external_field,
            "weight_after_rd": external_weight,
            "sets_one_based": [column + 1 for column in external],
        }
    returned_weight, returned_source, returned = min(
        alternatives, key=lambda item: (item[0], item[1])
    )
    plan["combined"] = {
        "accepted_llm_refinements": accepted_count,
        "weight_before_rd": float(instance.costs[before].sum()),
        "weight_after_rd": decomposed_weight,
        "set_count_before_rd": len(before),
        "set_count_after_rd": len(after),
        "sets_one_based": [column + 1 for column in after],
        "covers_universe": covers,
        "global_wg_rd_weight": global_wg_weight,
        "global_wg_rd_set_count": len(global_wg),
        "global_wg_rd_sets_one_based": [column + 1 for column in global_wg],
        "global_wg_seconds": global_wg_seconds,
        "supplied_global_incumbent": external_record,
        "returned_source": returned_source,
        "returned_weight": returned_weight,
        "returned_sets_one_based": [column + 1 for column in returned],
    }
    checkpoint(output_dir / "result.json", plan)
    (output_dir / "report.md").write_text(markdown_report(plan), encoding="utf-8")
    eligible_blocks = [
        block for block in blocks if block.local_result.get("llm_refinement_eligible")
    ]
    manifest = {
        "response_format": {"sets": ["one-based original candidate-set indices"]},
        "response_directory": str(responses_dir.resolve()),
        "eligible_block_count": len(eligible_blocks),
        "ineligible_block_count": len(blocks) - len(eligible_blocks),
        "ineligibility_rule": (
            "Do not query an LLM when HiGHS proved optimality over the local "
            "candidate pool and the prompt contains no candidates outside that pool."
        ),
        "blocks": [
            {
                "block": block.block_id,
                "prompt": str((prompts_dir / f"block_{block.block_id:04d}.txt").resolve()),
                "response": str((responses_dir / f"block_{block.block_id:04d}.json").resolve()),
                "timeout_seconds": block.llm_seconds,
            }
            for block in eligible_blocks
        ],
    }
    checkpoint(output_dir / "llm_manifest.json", manifest)
    print(
        f"Decomposed weight {decomposed_weight:g}; global WG-RD "
        f"{global_wg_weight:g}; returned {plan['combined']['returned_weight']:g} "
        f"from {returned_source}; results in {output_dir}",
        flush=True,
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("instance", help="OR-Library name, e.g. rail2536")
    parser.add_argument("--data-root", default=str(DATA_ROOT))
    parser.add_argument("--lp-result", required=True, help="certified full-LP support JSON")
    parser.add_argument("--lp-support-tolerance", type=float, default=1e-6)
    parser.add_argument("--max-block-elements", type=int, default=32)
    parser.add_argument("--max-raw-candidates", type=int, default=75000)
    parser.add_argument("--max-local-candidates", type=int, default=25000)
    parser.add_argument("--max-partition-crossing-sets", type=int, default=200)
    parser.add_argument("--max-prompt-candidates", type=int, default=3000)
    parser.add_argument("--prompt-token-budget", type=int, default=100000)
    parser.add_argument("--characters-per-token", type=float, default=1.7)
    parser.add_argument("--total-deadline", type=float, default=7200.0)
    parser.add_argument("--partition-reserve", type=float, default=120.0)
    parser.add_argument("--global-reserve", type=float, default=300.0)
    parser.add_argument("--llm-fraction", type=float, default=0.6)
    parser.add_argument("--minimum-stage-seconds", type=float, default=5.0)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--responses-dir")
    parser.add_argument(
        "--reuse-local-results-from",
        help=(
            "baseline output root, instance directory, or local_results directory; "
            "unchanged blocks are reused only after hash and target-row checks"
        ),
    )
    parser.add_argument(
        "--global-incumbent",
        help="verified full-cover JSON used as an additional safety baseline",
    )
    parser.add_argument(
        "--partition-response",
        help="JSON moves proposed in response to partition_refinement_prompt.txt",
    )
    parser.add_argument("--output-dir", default="experiments/results/large_wsc_instances")
    parser.add_argument("--plan-only", action="store_true")
    parser.add_argument(
        "--restart",
        action="store_true",
        help="recompute saved per-block local results",
    )
    args = parser.parse_args()
    positive = (
        args.max_block_elements,
        args.max_raw_candidates,
        args.max_local_candidates,
        args.max_partition_crossing_sets,
        args.max_prompt_candidates,
        args.prompt_token_budget,
        args.characters_per_token,
        args.total_deadline,
        args.threads,
    )
    if any(value <= 0 for value in positive):
        parser.error("sizes, budgets, deadline, and thread count must be positive")
    if not 0 <= args.llm_fraction <= 1:
        parser.error("--llm-fraction must lie in [0,1]")
    if args.partition_reserve < 0 or args.global_reserve < 0 or args.minimum_stage_seconds < 0:
        parser.error("deadline reserves and minimum stage time cannot be negative")
    return args


if __name__ == "__main__":
    run(parse_args())
