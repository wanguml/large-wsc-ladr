#!/usr/bin/env python3
"""Run a matched ablation of decomposition-guided local WSC search.

For each large railway instance, the experiment supplies the same local search
engine with either (a) the cover assembled from the original LP-guided
decomposition or (b) the cover assembled from its accepted LLM-refined
decomposition.  Both branches use the same LP information, pool caps, HiGHS
threads, LNS seed, and local continuation-time allowance.  The latency and
cost of every LLM call used to select the refined decomposition are reported
separately for end-to-end accounting.

The program makes no LLM calls.  It orchestrates the existing verified local
runner and summarizes whether the refined decomposition helps a subsequent
restricted ILP, LNS, or a sequential continuation in either order.
"""

from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PROTOCOL = (
    ROOT / "Large_WSC_Instances" / "decomposition_guided_search_protocol.json"
)
DEFAULT_OUTPUT = (
    ROOT / "experiments" / "results" / "large_wsc_decomposition_guided_search_v2"
)


def rooted(value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else ROOT / path


def read_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"expected a JSON object: {path}")
    return value


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def cover_indices(data: dict[str, Any]) -> list[int]:
    fields = (
        "best_sets_one_based",
        "sets_one_based",
        "returned_sets_one_based",
        "incumbent_sets_one_based",
        "selected_sets_one_based",
    )
    for field in fields:
        raw = data.get(field)
        if isinstance(raw, list) and raw and all(type(value) is int for value in raw):
            return sorted(set(raw))
    combined = data.get("combined")
    if isinstance(combined, dict):
        return cover_indices(combined)
    raise ValueError("result contains no recognized nonempty cover field")


def cover_weight(data: dict[str, Any]) -> float:
    combined = data.get("combined")
    if isinstance(combined, dict):
        for field in ("weight_after_rd", "final_weight", "weight"):
            value = combined.get(field)
            if isinstance(value, (int, float)):
                return float(value)
    for field in ("best_weight", "final_weight", "weight_after_rd", "weight"):
        value = data.get(field)
        if isinstance(value, (int, float)):
            return float(value)
    raise ValueError("result contains no recognized cover weight")


def load_protocol(path: Path) -> dict[str, Any]:
    protocol = read_object(path)
    required = (
        "continuation_seconds",
        "threads",
        "master_pool_size",
        "repair_pool_size",
        "lns_neighborhood_count",
        "lns_neighborhood_seconds",
        "lns_destroy_fraction",
        "lns_seed",
        "instances",
    )
    missing = [field for field in required if field not in protocol]
    if missing:
        raise ValueError(f"protocol omits {', '.join(missing)}")
    instances = protocol["instances"]
    if not isinstance(instances, list) or not instances:
        raise ValueError("protocol contains no instances")
    for spec in instances:
        if not isinstance(spec.get("name"), str):
            raise ValueError("instance entry omits name")
        for field in (
            "lp_result",
            "original_decomposition",
            "refined_decomposition",
            "llm_response",
        ):
            if not isinstance(spec.get(field), str):
                raise ValueError(f"instance entry omits {field}")
            if not rooted(spec[field]).exists():
                raise ValueError(f"missing input: {rooted(spec[field])}")
        responses = spec.get("llm_responses")
        if not isinstance(responses, list) or not responses:
            raise ValueError(f"{spec['name']}: no llm_responses list")
        if any(not isinstance(value, str) for value in responses):
            raise ValueError(f"{spec['name']}: invalid llm_responses list")
        for response in responses:
            if not rooted(response).exists():
                raise ValueError(f"missing input: {rooted(response)}")
        original = read_object(rooted(spec["original_decomposition"]))
        refined = read_object(rooted(spec["refined_decomposition"]))
        if original.get("instance") != spec["name"] or refined.get("instance") != spec["name"]:
            raise ValueError(f"{spec['name']}: decomposition result has wrong instance")
        refinement = refined.get("partition_refinement")
        if not isinstance(refinement, dict) or not refinement.get("accepted"):
            raise ValueError(f"{spec['name']}: refined decomposition was not accepted")
        if cover_weight(refined) >= cover_weight(original) - 1e-9:
            raise ValueError(
                f"{spec['name']}: selected refined decomposition is not lighter"
            )
    return protocol


def choose_instances(
    protocol: dict[str, Any], requested: str | None
) -> list[dict[str, Any]]:
    if requested is None:
        return protocol["instances"]
    selected = [spec for spec in protocol["instances"] if spec["name"] == requested]
    if not selected:
        raise ValueError(f"unknown instance {requested!r}")
    return selected


def llm_metadata(spec: dict[str, Any]) -> tuple[float, float | None]:
    total_latency = 0.0
    total_cost = 0.0
    cost_complete = True
    for response_path in spec["llm_responses"]:
        response = read_object(rooted(response_path))
        call = response.get("_call")
        if not isinstance(call, dict):
            raise ValueError(f"{response_path}: LLM response has no _call metadata")
        latency = call.get("wall_seconds")
        cost = call.get("reported_cost_usd")
        if not isinstance(latency, (int, float)) or latency < 0:
            raise ValueError(f"{response_path}: invalid LLM latency")
        if cost is None:
            cost_complete = False
        elif not isinstance(cost, (int, float)) or cost < 0:
            raise ValueError(f"{response_path}: invalid LLM cost")
        else:
            total_cost += float(cost)
        total_latency += float(latency)
    return total_latency, total_cost if cost_complete else None


def result_path(output: Path, instance: str, branch: str, method: str) -> Path:
    return output / branch / method / f"{instance}.json"


def materialize_decomposition_cover(
    output: Path, spec: dict[str, Any], branch: str
) -> Path:
    """Write only the assembled decomposition cover, not its safeguarded output."""
    decomposition_field = (
        "original_decomposition" if branch == "original" else "refined_decomposition"
    )
    source = rooted(spec[decomposition_field])
    data = read_object(source)
    indices = cover_indices(data)
    weight = cover_weight(data)
    target = output / "inputs" / branch / f"{spec['name']}.json"
    write_json(
        target,
        {
            "instance": spec["name"],
            "instance_sha256": data.get("instance_sha256"),
            "source_decomposition": str(source.resolve()),
            "source_component": "combined.sets_one_based",
            "best_weight": weight,
            "best_sets_one_based": indices,
        },
    )
    return target


def local_deadline(
    protocol: dict[str, Any], spec: dict[str, Any], branch: str
) -> float:
    total = float(protocol["continuation_seconds"])
    if branch == "refined" and protocol.get(
        "llm_latency_counts_against_continuation_seconds", True
    ):
        latency, _ = llm_metadata(spec)
        total -= latency
    if total <= 0:
        raise ValueError(f"{spec['name']}: no local time remains after LLM latency")
    return total


def search_command(
    protocol: dict[str, Any],
    spec: dict[str, Any],
    output: Path,
    branch: str,
    method: str,
    restart: bool,
) -> list[str]:
    incumbent_path = materialize_decomposition_cover(output, spec, branch)
    incumbent_count = len(cover_indices(read_object(incumbent_path)))
    deadline = local_deadline(protocol, spec, branch)
    modes = {
        "lns": "classical-lns",
        "master": "restricted-master",
        "hybrid": "hybrid",
        "reverse-hybrid": "lns-then-master",
    }
    if method not in modes:
        raise ValueError(f"unsupported search method {method!r}")
    mode = modes[method]
    command = [
        sys.executable,
        str(ROOT / "experiments" / "large_wsc_deadline_search.py"),
        spec["name"],
        "--incumbent",
        str(incumbent_path),
        "--lp-result",
        str(rooted(spec["lp_result"])),
        "--mode",
        mode,
        "--deadline",
        f"{deadline:.9f}",
        "--master-pool-size",
        str(protocol["master_pool_size"]),
        "--threads",
        str(protocol["threads"]),
        "--output",
        str(result_path(output, spec["name"], branch, method)),
    ]
    if method in ("lns", "hybrid", "reverse-hybrid"):
        destroy_size = max(
            2, round(float(protocol["lns_destroy_fraction"]) * incumbent_count)
        )
        neighborhood_count = int(protocol["lns_neighborhood_count"])
        neighborhood_seconds = float(protocol["lns_neighborhood_seconds"])
        if method in ("hybrid", "reverse-hybrid"):
            rilp_seconds = float(protocol.get("hybrid_rilp_seconds", 0))
            if not 0 < rilp_seconds < deadline:
                raise ValueError(
                    "hybrid_rilp_seconds must lie strictly between zero and "
                    "the local continuation deadline"
                )
            lns_seconds = deadline - rilp_seconds
            neighborhood_seconds = lns_seconds / neighborhood_count
            command.extend(["--master-seconds", f"{rilp_seconds:.9f}"])
        command.extend(
            [
                "--repair-pool-size",
                str(protocol["repair_pool_size"]),
                "--neighborhood-count",
                str(neighborhood_count),
                "--destroy-size",
                str(destroy_size),
                "--neighborhood-seconds",
                f"{neighborhood_seconds:.9f}",
                "--seed",
                str(protocol["lns_seed"]),
            ]
        )
    if restart:
        command.append("--restart")
    return command


def iter_runs(
    protocol: dict[str, Any], requested: str | None, method: str
):
    if method == "both":
        methods = ("lns", "master")
    elif method == "all":
        methods = ("lns", "master", "hybrid", "reverse-hybrid")
    else:
        methods = (method,)
    for spec in choose_instances(protocol, requested):
        for selected_method in methods:
            for branch in ("original", "refined"):
                yield spec, branch, selected_method


def command_status(
    protocol: dict[str, Any], output: Path, requested: str | None, method: str
) -> None:
    for spec, branch, selected_method in iter_runs(protocol, requested, method):
        target = result_path(output, spec["name"], branch, selected_method)
        state = "complete" if target.exists() else "pending"
        original = cover_weight(read_object(rooted(spec["original_decomposition"])))
        refined = cover_weight(read_object(rooted(spec["refined_decomposition"])))
        latency, _ = llm_metadata(spec)
        print(
            f"{spec['name']} {branch} {selected_method}: {state}; "
            f"starts={original:g}/{refined:g}; llm={latency:.1f}s; "
            f"local-budget={local_deadline(protocol, spec, branch):.1f}s"
        )


def command_commands(
    protocol: dict[str, Any],
    output: Path,
    requested: str | None,
    method: str,
    restart: bool,
) -> None:
    for spec, branch, selected_method in iter_runs(protocol, requested, method):
        print(" ".join(search_command(
            protocol, spec, output, branch, selected_method, restart
        )))


def command_run(
    protocol: dict[str, Any],
    output: Path,
    requested: str | None,
    method: str,
    restart: bool,
) -> None:
    for spec, branch, selected_method in iter_runs(protocol, requested, method):
        target = result_path(output, spec["name"], branch, selected_method)
        if target.exists() and not restart:
            print(f"Skipping existing result {target}")
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        print(
            f"Running {spec['name']} {branch} {selected_method} for "
            f"{local_deadline(protocol, spec, branch):.1f}s local time",
            flush=True,
        )
        subprocess.run(
            search_command(
                protocol, spec, output, branch, selected_method, restart
            ),
            cwd=ROOT,
            check=True,
        )


def weight_at_cutoff(result: dict[str, Any], cutoff: float) -> float:
    events = result.get("events")
    if not isinstance(events, list) or not events:
        raise ValueError("search result has no anytime events")
    eligible = [
        float(event["weight"])
        for event in events
        if float(event["elapsed_seconds"]) <= cutoff + 1e-9
    ]
    if not eligible:
        raise ValueError("search result has no incumbent at the comparison cutoff")
    return min(eligible)


def first_discovery_time(result: dict[str, Any], weight: float) -> float:
    events = result.get("events")
    if not isinstance(events, list) or not events:
        raise ValueError("search result has no anytime events")
    times = [
        float(event["elapsed_seconds"])
        for event in events
        if float(event["weight"]) <= weight + 1e-9
    ]
    if not times:
        raise ValueError("terminal weight has no discovery event")
    return min(times)


def summary_rows(
    protocol: dict[str, Any], output: Path, requested: str | None, method: str
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if method == "both":
        methods = ("lns", "master")
    elif method == "all":
        methods = ("lns", "master", "hybrid", "reverse-hybrid")
    else:
        methods = (method,)
    for spec in choose_instances(protocol, requested):
        latency, cost = llm_metadata(spec)
        for selected_method in methods:
            paths = {
                branch: result_path(output, spec["name"], branch, selected_method)
                for branch in ("original", "refined")
            }
            if any(not path.exists() for path in paths.values()):
                continue
            results = {branch: read_object(path) for branch, path in paths.items()}
            cutoff = float(protocol["continuation_seconds"])
            original_best = weight_at_cutoff(results["original"], cutoff)
            refined_best = weight_at_cutoff(results["refined"], cutoff)
            original_terminal = float(results["original"]["best_weight"])
            refined_terminal = float(results["refined"]["best_weight"])
            row = {
                "instance": spec["name"],
                "method": selected_method,
                "original_start": float(results["original"]["initial_weight"]),
                "refined_start": float(results["refined"]["initial_weight"]),
                "original_final": original_best,
                "refined_final": refined_best,
                "comparison_cutoff_seconds": cutoff,
                "original_terminal": original_terminal,
                "refined_terminal": refined_terminal,
                "original_terminal_discovery_seconds": first_discovery_time(
                    results["original"], original_terminal
                ),
                "refined_terminal_discovery_seconds": first_discovery_time(
                    results["refined"], refined_terminal
                ),
                "refined_advantage": original_best - refined_best,
                "winner": (
                    "refined" if refined_best < original_best - 1e-9
                    else "original" if original_best < refined_best - 1e-9
                    else "tie"
                ),
                "terminal_refined_advantage": original_terminal - refined_terminal,
                "terminal_winner": (
                    "refined" if refined_terminal < original_terminal - 1e-9
                    else "original" if original_terminal < refined_terminal - 1e-9
                    else "tie"
                ),
                "llm_latency_seconds": latency,
                "llm_cost_usd": cost,
                "original_local_budget_seconds": local_deadline(
                    protocol, spec, "original"
                ),
                "refined_local_budget_seconds": local_deadline(
                    protocol, spec, "refined"
                ),
                "original_elapsed_seconds": float(results["original"]["elapsed_seconds"]),
                "refined_elapsed_seconds_including_llm": (
                    latency + float(results["refined"]["elapsed_seconds"])
                ),
                "safeguarded_final": min(original_best, refined_best),
            }
            rows.append(row)
    return rows


def command_summarize(
    protocol: dict[str, Any], output: Path, requested: str | None, method: str
) -> None:
    rows = summary_rows(protocol, output, requested, method)
    method_count = 2 if method == "both" else 4 if method == "all" else 1
    expected = len(choose_instances(protocol, requested)) * method_count
    if len(rows) != expected:
        raise ValueError(
            f"only {len(rows)} of {expected} matched comparisons are complete"
        )
    suffix = "" if method == "both" else f"_{method}"
    write_json(output / f"summary{suffix}.json", rows)
    with (output / f"summary{suffix}.csv").open(
        "w", newline="", encoding="utf-8"
    ) as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    cutoff = float(protocol["continuation_seconds"])
    lines = [
        "# Decomposition-guided local-search ablation",
        "",
        "Positive advantage means that the accepted LLM-refined decomposition "
        "led to a lighter downstream cover under the matched continuation allowance.",
        "",
        f"The strict columns use the declared {cutoff:g}-second checkpoint.  Terminal "
        "columns include the incumbent returned after solver-shutdown overhead.",
        "",
        f"| Instance | Method | Original start | Refined start | Original at {cutoff:g} s | Refined at {cutoff:g} s | Original terminal | Refined terminal | Strict winner | Terminal winner |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---|---|",
    ]
    for row in rows:
        method_label = {
            "master": "RILP",
            "lns": "LNS",
            "hybrid": "RILP then LNS",
            "reverse-hybrid": "LNS then RILP",
        }[row["method"]]
        lines.append(
            f"| {row['instance']} | {method_label} | {row['original_start']:g} | "
            f"{row['refined_start']:g} | {row['original_final']:g} | "
            f"{row['refined_final']:g} | {row['original_terminal']:g} "
            f"({row['original_terminal_discovery_seconds']:.3f} s) | "
            f"{row['refined_terminal']:g} "
            f"({row['refined_terminal_discovery_seconds']:.3f} s) | "
            f"{row['winner']} | "
            f"{row['terminal_winner']} |"
        )
    total_original = sum(float(row["original_final"]) for row in rows)
    total_refined = sum(float(row["refined_final"]) for row in rows)
    wins = sum(row["winner"] == "refined" for row in rows)
    terminal_wins = sum(row["terminal_winner"] == "refined" for row in rows)
    lines.extend(
        [
            "",
            f"Across the {len(rows)} matched comparisons, the refined branch wins "
            f"{wins}; aggregate final weights are {total_original:g} (original) "
            f"and {total_refined:g} (refined).",
            f"The refined branch wins {terminal_wins} comparisons by terminal "
            "incumbent when shutdown overhead is included.",
            "",
        ]
    )
    (output / f"summary{suffix}.md").write_text(
        "\n".join(lines), encoding="utf-8"
    )
    print("\n".join(lines))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("status", "commands", "run", "summarize"))
    parser.add_argument("--protocol", default=str(DEFAULT_PROTOCOL))
    parser.add_argument("--output-root", default=str(DEFAULT_OUTPUT))
    parser.add_argument("--instance")
    parser.add_argument(
        "--method",
        choices=("all", "both", "lns", "master", "hybrid", "reverse-hybrid"),
        default="both",
    )
    parser.add_argument("--restart", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    protocol = load_protocol(Path(args.protocol))
    output = Path(args.output_root)
    if args.command == "status":
        command_status(protocol, output, args.instance, args.method)
    elif args.command == "commands":
        command_commands(
            protocol, output, args.instance, args.method, args.restart
        )
    elif args.command == "run":
        command_run(protocol, output, args.instance, args.method, args.restart)
    else:
        command_summarize(protocol, output, args.instance, args.method)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"error: {error}") from error
