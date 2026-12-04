#!/usr/bin/env python3
"""Resumable block-scale experiment. Only `call/run --run-claude` makes model calls.

Keep all candidate caps fixed; select by assembled cover weight, not safeguarded
incumbent weight. Failed calls are saved attempts, not silently retried. The
downstream comparison always retains the original cover as a fallback.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

import large_wsc_panel as panel
from large_wsc_decomposition_guided_search import cover_indices, cover_weight

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PROTOCOL = ROOT / "Large_WSC_Instances/block_scale_rail2586_n256_protocol.json"
DEFAULT_OUTPUT = ROOT / "experiments/results/large_wsc_rail2586_n256_v1"


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def select_cover(baseline, candidates):
    """Candidates are (repetition, path, result); exact ties retain baseline."""
    best = (0, baseline[0], baseline[1])
    for repetition, path, result in sorted(candidates):
        if cover_weight(result) < cover_weight(best[2]):
            best = (repetition, path, result)
    return best


def block_statistics(plan):
    blocks = plan["blocks"]
    sizes = sorted(len(block["rows_one_based"]) for block in blocks)
    return {
        "block_count": len(sizes), "min_elements": min(sizes),
        "max_elements": max(sizes), "mean_elements": sum(sizes) / len(sizes),
        "blocks_over_32_elements": sum(size > 32 for size in sizes),
        "max_raw_candidates": max(b["raw_candidate_count"] for b in blocks),
        "max_local_pool": max(b["candidate_pool_size"] for b in blocks),
        "element_counts": sizes,
    }


def checked_run(command, output, label):
    print("Running:", " ".join(map(str, command)), flush=True)
    started = time.monotonic()
    completed = subprocess.run(command, cwd=ROOT, check=False)
    timing_path = output / "stage_timings.json"
    timings = read(timing_path) if timing_path.exists() else []
    timings.append({"stage": label, "wall_seconds": time.monotonic() - started,
                    "return_code": completed.returncode})
    save(timing_path, timings)
    completed.check_returncode()


def run(protocol, output, args):
    spec = protocol["instances"][0]
    name = spec["name"]
    baseline = output / "baseline" / name / "result.json"
    native = [sys.executable, str(ROOT / "experiments/large_wsc_instances.py"),
              name, "--lp-result", str(panel.path_from_root(spec["lp_result"])),
              *panel.common_args(protocol)]
    if args.command == "prepare":
        if not baseline.exists():
            checked_run(native + ["--output-dir", str(output / "baseline"),
                        "--global-incumbent", str(panel.path_from_root(spec["global_incumbent"]))],
                        output, "baseline")
        else:
            print("Reusing saved baseline; not rerunning local solves.")
    elif args.command == "call":
        if not args.run_claude:
            raise ValueError("No calls made: add --run-claude to authorize the three queries")
        if not baseline.exists():
            raise ValueError("Run prepare first")
        prompt = output / "baseline" / name / "partition_refinement_prompt.txt"
        estimated = len(prompt.read_text(encoding="utf-8")) / protocol["parameters"]["characters_per_token"]
        if estimated > protocol["parameters"]["prompt_token_budget"]:
            raise ValueError("Estimated prompt size exceeds protocol input budget; no calls made")
        for repetition in range(1, protocol["partition_repetitions"] + 1):
            record = panel.call_record_path(output, name, repetition)
            response = panel.response_path(output, name, repetition)
            if record.exists() or response.exists():
                print(f"Skipping saved attempt {repetition}; failures are not silently retried")
                continue
            panel.command_call(protocol, output, run_claude=True,
                               requested_instance=name, requested_repetition=repetition,
                               timeout=args.timeout, restart=False)
    elif args.command == "evaluate":
        if not baseline.exists():
            raise ValueError("Run prepare first")
        for repetition in range(1, protocol["partition_repetitions"] + 1):
            response = panel.response_path(output, name, repetition)
            result = output / "refined" / f"r{repetition:02d}" / name / "result.json"
            if response.exists() and not result.exists():
                checked_run(native + ["--output-dir", str(result.parents[1]),
                            "--partition-response", str(response),
                            "--reuse-local-results-from", str(output / "baseline"),
                            "--global-incumbent", str(panel.path_from_root(spec["global_incumbent"]))],
                            output, f"evaluate-r{repetition:02d}")
    elif args.command == "continue":
        report = make_report(protocol, output)
        if not report["all_attempts_evaluated"]:
            raise ValueError("Complete all three call attempts and evaluate saved responses first")
        selection = report["selection"]
        for branch, source in (("original", baseline),
                               ("refined", Path(selection["path"]))):
            if branch == "refined" and selection["repetition"] == 0:
                print("No improving refined start: reuse the original continuation, no duplicate solve")
                continue
            target = output / "continuation" / branch / f"{name}.json"
            if target.exists():
                print(f"Reusing {target}")
                continue
            data = read(source)
            incumbent = output / "continuation" / "inputs" / f"{branch}.json"
            save(incumbent, {"instance": name, "instance_sha256": data["instance_sha256"],
                             "source_decomposition": str(source),
                             "best_weight": cover_weight(data),
                             "best_sets_one_based": cover_indices(data)})
            p = protocol["continuation"]
            count = p["lns_neighborhood_count"]
            lns_seconds = p["continuation_seconds"] - p["hybrid_rilp_seconds"]
            checked_run([
                sys.executable, str(ROOT / "experiments/large_wsc_deadline_search.py"), name,
                "--incumbent", str(incumbent), "--lp-result",
                str(panel.path_from_root(spec["continuation_lp_result"])),
                "--mode", "lns-then-master", "--deadline", str(p["continuation_seconds"]),
                "--master-seconds", str(p["hybrid_rilp_seconds"]),
                "--master-pool-size", str(p["master_pool_size"]),
                "--repair-pool-size", str(p["repair_pool_size"]),
                "--neighborhood-count", str(count),
                "--neighborhood-seconds", str(lns_seconds / count),
                "--destroy-size", str(max(2, round(p["lns_destroy_fraction"] * len(cover_indices(data))))),
                "--seed", str(p["lns_seed"]), "--threads", str(p["threads"]),
                "--output", str(target)], output, f"continuation-{branch}")
    report = make_report(protocol, output)
    save(output / "summary.json", report)
    print(json.dumps(report, indent=2))


def make_report(protocol, output):
    name = protocol["instances"][0]["name"]
    baseline = output / "baseline" / name / "result.json"
    report = {"protocol_id": protocol["protocol_id"], "instance": name,
              "baseline_complete": baseline.exists(), "attempts": []}
    plan = output / "baseline" / name / "plan.json"
    if not plan.exists():
        plan = output / "plans" / name / "plan.json"
    if plan.exists():
        stats = block_statistics(read(plan))
        report["block_statistics"] = {k: v for k, v in stats.items() if k != "element_counts"}
        save(output / "block_statistics.json", stats)
    candidates = []
    for repetition in range(1, protocol["partition_repetitions"] + 1):
        record_path = panel.call_record_path(output, name, repetition)
        response = panel.response_path(output, name, repetition)
        result = output / "refined" / f"r{repetition:02d}" / name / "result.json"
        record = read(record_path) if record_path.exists() else {}
        attempt = {"repetition": repetition, "record_saved": record_path.exists(),
                   "response_saved": response.exists(), "evaluated": result.exists(),
                   "wall_seconds": record.get("wall_seconds"),
                   "reported_cost_usd": record.get("reported_cost_usd")}
        if result.exists():
            data = read(result)
            attempt["assembled_weight"] = cover_weight(data)
            candidates.append((repetition, result, data))
        report["attempts"].append(attempt)
    report["all_attempts_evaluated"] = all(
        a["record_saved"] and (a["evaluated"] or not a["response_saved"])
        for a in report["attempts"])
    recorded_attempts = [a for a in report["attempts"] if a["record_saved"]]
    report["call_accounting"] = {
        "saved_attempts": len(recorded_attempts),
        "total_wall_seconds": sum(a["wall_seconds"] or 0 for a in recorded_attempts),
        "reported_cost_usd": sum(a["reported_cost_usd"] or 0 for a in recorded_attempts),
        "cost_complete": all(a["reported_cost_usd"] is not None for a in recorded_attempts),
    }
    if baseline.exists():
        base = read(baseline)
        repetition, path, data = select_cover((baseline, base), candidates)
        report["initial_weight"] = cover_weight(base)
        report["selection"] = {"repetition": repetition, "path": str(path),
                               "assembled_weight": cover_weight(data),
                               "result_sha256": digest(path)}
        report["downstream"] = {}
        for branch in ("original", "refined"):
            actual_branch = "original" if branch == "refined" and repetition == 0 else branch
            target = output / "continuation" / actual_branch / f"{name}.json"
            if target.exists():
                result = read(target)
                eligible = [event for event in result["events"]
                            if event["elapsed_seconds"] <= protocol["continuation"]["continuation_seconds"]]
                best = min(eligible, key=lambda event: event["weight"])
                report["downstream"][branch] = {
                    "weight_at_10_minutes": best["weight"],
                    "discovery_seconds": best["elapsed_seconds"],
                    "terminal_weight": result.get("best_weight"),
                    "elapsed_seconds": result.get("elapsed_seconds"),
                    "reused_original": actual_branch != branch}
    old = panel.path_from_root(protocol["comparison_results"])
    if old.exists():
        report["historical_n32_comparison"] = [r for r in read(old) if r["instance"] == name]
    additional = protocol.get("additional_comparison_results")
    if additional and panel.path_from_root(additional).exists():
        previous = read(panel.path_from_root(additional))
        report["historical_n256_comparison"] = {
            "initial_weight": previous.get("initial_weight"),
            "selection": previous.get("selection"),
            "downstream": previous.get("downstream"),
        }
    report["timing_note"] = (
        "Ten minutes matches local continuation only. Report all call and local evaluation costs separately. "
        "stage_timings.json records newly orchestrated stages; imported/resumed preparation time is not inferred. "
        "The saved LP runtime is a separately charged prerequisite, not a new solve in this experiment.")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "call", "evaluate", "continue", "status", "run"))
    parser.add_argument("--protocol", type=Path, default=DEFAULT_PROTOCOL)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--run-claude", action="store_true")
    parser.add_argument("--timeout", type=int, default=1200)
    args = parser.parse_args()
    if args.command == "run" and not args.run_claude:
        parser.error("run includes model calls; add --run-claude or choose a local-only stage")
    protocol = panel.load_protocol(args.protocol)
    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    identity = output / "protocol_snapshot.json"
    if identity.exists() and read(identity) != protocol:
        raise ValueError("Protocol changed: choose a new output directory")
    save(identity, protocol)
    if args.command == "run":
        for stage in ("prepare", "call", "evaluate", "continue"):
            args.command = stage
            run(protocol, output, args)
    else:
        run(protocol, output, args)


if __name__ == "__main__":
    main()
