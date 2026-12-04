#!/usr/bin/env python3
"""Prepare, run, evaluate, and summarize the frozen seven-instance WSC panel.

``plan`` and ``baseline`` run only local code.  ``call`` invokes Claude only
when the explicit ``--run-claude`` flag is present, ``status`` lists missing
response files, and ``evaluate`` verifies saved responses locally.  Every
repetition starts from the same initial partition; refinements are not chained.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PROTOCOL = ROOT / "Large_WSC_Instances" / "panel_protocol.json"
DEFAULT_OUTPUT = ROOT / "experiments" / "results" / "large_wsc_panel_v1"


def load_protocol(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data.get("instances"), list) or not data["instances"]:
        raise ValueError("protocol has no instances")
    if int(data.get("partition_repetitions", 0)) <= 0:
        raise ValueError("protocol has no positive repetition count")
    return data


def path_from_root(value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else ROOT / path


def common_args(protocol: dict[str, Any]) -> list[str]:
    p = protocol["parameters"]
    return [
        "--max-block-elements", str(p["max_block_elements"]),
        "--max-raw-candidates", str(p["max_raw_candidates"]),
        "--max-local-candidates", str(p["max_local_candidates"]),
        "--max-prompt-candidates", str(p["max_prompt_candidates"]),
        "--prompt-token-budget", str(p["prompt_token_budget"]),
        "--characters-per-token", str(p["characters_per_token"]),
        "--total-deadline", str(p["total_deadline_seconds"]),
        "--partition-reserve", str(p["partition_reserve_seconds"]),
        "--global-reserve", str(p["global_reserve_seconds"]),
        "--llm-fraction", str(p["llm_fraction"]),
        "--minimum-stage-seconds", str(p["minimum_stage_seconds"]),
        "--threads", str(p["threads"]),
    ]


def invoke(instance: dict[str, Any], protocol: dict[str, Any], extra: list[str]) -> None:
    lp_result = path_from_root(instance["lp_result"])
    if not lp_result.exists():
        raise FileNotFoundError(f"missing LP guide for {instance['name']}: {lp_result}")
    command = [
        sys.executable,
        str(ROOT / "experiments" / "large_wsc_instances.py"),
        instance["name"],
        "--lp-result", str(lp_result),
        *common_args(protocol),
        *extra,
    ]
    print("Running:", " ".join(command), flush=True)
    subprocess.run(command, cwd=ROOT, check=True)


def command_plan(protocol: dict[str, Any], output: Path) -> None:
    plan_root = output / "plans"
    for instance in protocol["instances"]:
        invoke(instance, protocol, ["--output-dir", str(plan_root), "--plan-only"])


def command_baseline(protocol: dict[str, Any], output: Path) -> None:
    baseline_root = output / "baseline"
    for instance in protocol["instances"]:
        incumbent = path_from_root(instance["global_incumbent"])
        if not incumbent.exists():
            raise FileNotFoundError(f"missing global incumbent: {incumbent}")
        invoke(
            instance,
            protocol,
            [
                "--output-dir", str(baseline_root),
                "--global-incumbent", str(incumbent),
            ],
        )


def response_path(output: Path, name: str, repetition: int) -> Path:
    return output / "responses" / name / f"r{repetition:02d}.json"


def call_record_path(output: Path, name: str, repetition: int) -> Path:
    return output / "call_records" / name / f"r{repetition:02d}.json"


def parse_moves_response(text: str) -> dict[str, Any]:
    """Parse a model response without trusting any explanatory prose."""
    candidate = text.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", candidate, re.DOTALL | re.IGNORECASE)
    if fenced:
        candidate = fenced.group(1).strip()
    try:
        data = json.loads(candidate)
    except json.JSONDecodeError:
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start < 0 or end <= start:
            raise ValueError("response contains no JSON object")
        data = json.loads(candidate[start : end + 1])
    if not isinstance(data, dict) or not isinstance(data.get("moves"), list):
        raise ValueError("response must be a JSON object containing a moves list")
    return data


def call_claude(prompt: str, model: str, effort: str, timeout: int) -> dict[str, Any]:
    command = [
        "claude", "-p", "--no-session-persistence", "--tools", "",
        "--output-format", "json", "--model", model, "--effort", effort,
    ]
    started = time.monotonic()
    try:
        completed = subprocess.run(
            command,
            input=prompt,
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "timed_out": True,
            "wall_seconds": time.monotonic() - started,
            "error": "timeout",
            "response": "",
        }
    except OSError as error:
        return {
            "ok": False,
            "timed_out": False,
            "wall_seconds": time.monotonic() - started,
            "error": str(error),
            "response": "",
        }
    elapsed = time.monotonic() - started
    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError:
        payload = {"result": completed.stdout.strip()}
    response = payload.get("result", "") if isinstance(payload, dict) else ""
    ok = (
        completed.returncode == 0
        and isinstance(payload, dict)
        and not payload.get("is_error")
        and isinstance(response, str)
    )
    return {
        "ok": ok,
        "timed_out": False,
        "wall_seconds": elapsed,
        "return_code": completed.returncode,
        "error": completed.stderr[-2000:] if not ok else None,
        "response": response,
        "usage": payload.get("usage") if isinstance(payload, dict) else None,
        "model_usage": payload.get("modelUsage") if isinstance(payload, dict) else None,
        "reported_cost_usd": payload.get("total_cost_usd") if isinstance(payload, dict) else None,
    }


def selected_instances(protocol: dict[str, Any], requested: str | None) -> list[dict[str, Any]]:
    instances = protocol["instances"]
    if requested is None:
        return instances
    selected = [instance for instance in instances if instance["name"] == requested]
    if not selected:
        raise ValueError(f"unknown instance {requested!r}")
    return selected


def command_call(
    protocol: dict[str, Any],
    output: Path,
    *,
    run_claude: bool,
    requested_instance: str | None,
    requested_repetition: int | None,
    timeout: int,
    restart: bool,
) -> None:
    if not run_claude:
        raise SystemExit("No calls made. Add --run-claude to authorize model calls.")
    oracle = protocol["oracle"]
    model = str(oracle["model"])
    effort = str(oracle["effort"])
    maximum = int(protocol["partition_repetitions"])
    repetitions = [requested_repetition] if requested_repetition is not None else list(range(1, maximum + 1))
    if any(repetition is None or repetition < 1 or repetition > maximum for repetition in repetitions):
        raise ValueError(f"repetition must be between 1 and {maximum}")
    for instance in selected_instances(protocol, requested_instance):
        name = instance["name"]
        prompt_path = output / "baseline" / name / "partition_refinement_prompt.txt"
        if not prompt_path.exists():
            raise FileNotFoundError(f"missing frozen prompt: {prompt_path}")
        prompt = prompt_path.read_text(encoding="utf-8")
        prompt_sha256 = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
        for repetition in repetitions:
            assert repetition is not None
            response_file = response_path(output, name, repetition)
            record_file = call_record_path(output, name, repetition)
            if response_file.exists() and not restart:
                print(f"Skipping existing response {name}/r{repetition:02d}")
                continue
            print(f"Calling {model} ({effort}) for {name}/r{repetition:02d}", flush=True)
            result = call_claude(prompt, model, effort, timeout)
            record = {
                "protocol_id": protocol["protocol_id"],
                "instance": name,
                "repetition": repetition,
                "provider": oracle["provider"],
                "model": model,
                "effort": effort,
                "prompt_path": str(prompt_path.relative_to(ROOT)),
                "prompt_sha256": prompt_sha256,
                **result,
            }
            record_file.parent.mkdir(parents=True, exist_ok=True)
            record_file.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            if not result["ok"]:
                print(f"Call failed for {name}/r{repetition:02d}: {result.get('error')}")
                continue
            try:
                moves = parse_moves_response(result["response"])
            except (ValueError, json.JSONDecodeError) as error:
                print(f"Unparseable response for {name}/r{repetition:02d}: {error}")
                continue
            moves["_call"] = {
                "record": str(record_file.relative_to(ROOT)),
                "prompt_sha256": prompt_sha256,
                "wall_seconds": result.get("wall_seconds"),
                "usage": result.get("usage"),
                "model_usage": result.get("model_usage"),
                "reported_cost_usd": result.get("reported_cost_usd"),
            }
            response_file.parent.mkdir(parents=True, exist_ok=True)
            response_file.write_text(json.dumps(moves, indent=2) + "\n", encoding="utf-8")
            print(f"Saved parseable response to {response_file}")


def command_status(protocol: dict[str, Any], output: Path) -> None:
    missing_lp = []
    missing_baseline = []
    missing_response = []
    repetitions = int(protocol["partition_repetitions"])
    for instance in protocol["instances"]:
        name = instance["name"]
        if not path_from_root(instance["lp_result"]).exists():
            missing_lp.append(name)
        if not (output / "baseline" / name / "result.json").exists():
            missing_baseline.append(name)
        for repetition in range(1, repetitions + 1):
            if not response_path(output, name, repetition).exists():
                missing_response.append(f"{name}/r{repetition:02d}")
    print(f"missing LP guides: {len(missing_lp)} {missing_lp}")
    print(f"missing baselines: {len(missing_baseline)} {missing_baseline}")
    print(f"missing responses: {len(missing_response)}")
    for item in missing_response:
        print(" ", item)


def command_evaluate(protocol: dict[str, Any], output: Path) -> None:
    baseline_root = output / "baseline"
    repetitions = int(protocol["partition_repetitions"])
    for instance in protocol["instances"]:
        name = instance["name"]
        baseline = baseline_root / name / "result.json"
        if not baseline.exists():
            raise FileNotFoundError(f"missing baseline result: {baseline}")
        incumbent = path_from_root(instance["global_incumbent"])
        for repetition in range(1, repetitions + 1):
            response = response_path(output, name, repetition)
            if not response.exists():
                print(f"Skipping missing response {response}")
                continue
            refined_root = output / "refined" / f"r{repetition:02d}"
            invoke(
                instance,
                protocol,
                [
                    "--output-dir", str(refined_root),
                    "--partition-response", str(response),
                    "--reuse-local-results-from", str(baseline_root),
                    "--global-incumbent", str(incumbent),
                ],
            )


def result_row(
    result: dict[str, Any],
    repetition: int | None,
    *,
    response: dict[str, Any] | None = None,
    baseline_weight: float | None = None,
    baseline_returned_weight: float | None = None,
) -> dict[str, Any]:
    combined = result.get("combined", {})
    refinement = result.get("partition_refinement", {})
    call = response.get("_call", {}) if isinstance(response, dict) else {}
    weight = combined.get("weight_after_rd")
    improvement = None
    if repetition is not None and baseline_weight is not None and weight is not None:
        improvement = baseline_weight - float(weight)
    returned_weight = combined.get("returned_weight")
    safe_returned_weight = returned_weight
    safe_returned_source = combined.get("returned_source")
    if (
        repetition is not None
        and baseline_returned_weight is not None
        and (safe_returned_weight is None or baseline_returned_weight < float(safe_returned_weight))
    ):
        safe_returned_weight = baseline_returned_weight
        safe_returned_source = "unrefined-panel-baseline"
    return {
        "instance": result["instance"],
        "repetition": "baseline" if repetition is None else repetition,
        "partition_accepted": bool(refinement.get("accepted")),
        "partition_reason": refinement.get("reason"),
        "proposed_moves": refinement.get("proposed_move_count", 0),
        "accepted_moves": refinement.get("accepted_move_count", 0),
        "split_score": result.get("lp_split_penalty"),
        "weight_before_rd": combined.get("weight_before_rd"),
        "weight_after_rd": combined.get("weight_after_rd"),
        "improvement_over_unrefined": improvement,
        "set_count_after_rd": combined.get("set_count_after_rd"),
        "global_wg_rd_weight": combined.get("global_wg_rd_weight"),
        "returned_weight": returned_weight,
        "returned_source": combined.get("returned_source"),
        "safe_returned_weight": safe_returned_weight,
        "safe_returned_source": safe_returned_source,
        "call_wall_seconds": call.get("wall_seconds"),
        "reported_cost_usd": call.get("reported_cost_usd"),
        "usage": json.dumps(call.get("usage"), sort_keys=True) if call.get("usage") is not None else None,
    }


def command_summarize(protocol: dict[str, Any], output: Path) -> None:
    rows: list[dict[str, Any]] = []
    repetitions = int(protocol["partition_repetitions"])
    for instance in protocol["instances"]:
        name = instance["name"]
        baseline_path = output / "baseline" / name / "result.json"
        baseline_weight = None
        baseline_returned_weight = None
        if baseline_path.exists():
            baseline_result = json.loads(baseline_path.read_text())
            baseline_weight = baseline_result.get("combined", {}).get("weight_after_rd")
            baseline_returned_weight = baseline_result.get("combined", {}).get("returned_weight")
            rows.append(result_row(baseline_result, None))
        for repetition in range(1, repetitions + 1):
            result_path = output / "refined" / f"r{repetition:02d}" / name / "result.json"
            if result_path.exists():
                response_file = response_path(output, name, repetition)
                response = json.loads(response_file.read_text()) if response_file.exists() else None
                rows.append(
                    result_row(
                        json.loads(result_path.read_text()),
                        repetition,
                        response=response,
                        baseline_weight=baseline_weight,
                        baseline_returned_weight=baseline_returned_weight,
                    )
                )
    output.mkdir(parents=True, exist_ok=True)
    summary_json = output / "summary.json"
    summary_csv = output / "summary.csv"
    summary_json.write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
    if rows:
        with summary_csv.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    print(f"Wrote {len(rows)} rows to {summary_json} and {summary_csv}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("plan", "baseline", "call", "status", "evaluate", "summarize"))
    parser.add_argument("--protocol", default=str(DEFAULT_PROTOCOL))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT))
    parser.add_argument("--instance", help="restrict call to one named instance")
    parser.add_argument("--repetition", type=int, help="restrict call to one repetition")
    parser.add_argument("--timeout", type=int, default=1200, help="per-call timeout in seconds")
    parser.add_argument("--run-claude", action="store_true", help="authorize paid/subscription Claude calls")
    parser.add_argument("--restart", action="store_true", help="replace an existing response for selected calls")
    args = parser.parse_args()
    protocol = load_protocol(Path(args.protocol))
    output = Path(args.output_dir).resolve()
    if args.command == "call":
        command_call(
            protocol,
            output,
            run_claude=args.run_claude,
            requested_instance=args.instance,
            requested_repetition=args.repetition,
            timeout=args.timeout,
            restart=args.restart,
        )
        return
    {
        "plan": command_plan,
        "baseline": command_baseline,
        "status": command_status,
        "evaluate": command_evaluate,
        "summarize": command_summarize,
    }[args.command](protocol, output)


if __name__ == "__main__":
    main()
