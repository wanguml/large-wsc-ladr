#!/usr/bin/env python3
"""Verify saved primary covers and an exact rational rail2536 lower bound.

No solver, model calls, network, or LaTeX compilation. NumPy is used only to
parse the OR-Library integers; all certificate arithmetic is integer arithmetic.
"""
from __future__ import annotations

import argparse
from decimal import Decimal, ROUND_FLOOR
import hashlib
import json
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "experiments/results"
PANEL = RESULTS / "large_wsc_decomposition_guided_reverse_hybrid_v1"
NAMES = ("rail2536", "rail2586", "rail4284", "rail4872")
EXPECTED = ((690, 689), (1000, 986), (1124, 1095), (1591, 1597))


def verify_instance(name: str, data_dir: Path) -> dict:
    source = data_dir / (name + ".txt")
    if not source.exists():
        source = data_dir / name
    payload = source.read_bytes()
    digest = hashlib.sha256(payload).hexdigest()
    raw = np.fromstring(payload.decode("ascii"), dtype=np.int64, sep=" ")
    rows, columns = map(int, raw[:2])
    covers = []
    for branch in ("original", "refined"):
        path = PANEL / branch / "reverse-hybrid" / (name + ".json")
        record = json.loads(path.read_text())
        assert record["instance_sha256"] == digest, "instance hash mismatch"
        events = [e for e in record["events"] if e["elapsed_seconds"] <= 600]
        event = min(events, key=lambda e: e["weight"])
        chosen = event["sets_one_based"]
        assert len(chosen) == len(set(chosen)), "duplicate set index"
        assert all(type(j) is int and 1 <= j <= columns for j in chosen)
        covers.append(dict(branch=branch, chosen=set(chosen),
                           covered=set(), weight=0, event=event))

    dual = None
    denominator = 10**12
    if name == "rail2536":
        lp = json.loads((RESULTS / "railway_full_lp_certified" /
                         "rail2536_colgen_t180.json").read_text())
        assert lp["instance_sha256"] == digest
        assert len(lp["dual_y"]) == rows
        dual = []
        for value in lp["dual_y"]:
            number = Decimal(str(value))
            assert number.is_finite() and number >= 0
            dual.append(int((number * denominator).to_integral_value(
                rounding=ROUND_FLOOR)))
    cursor = 2
    for j in range(1, columns + 1):
        weight, count = map(int, raw[cursor:cursor + 2])
        assert weight > 0 and count >= 0
        cursor += 2
        elements = raw[cursor:cursor + count]
        assert len(elements) == count
        assert np.all((elements >= 1) & (elements <= rows))
        cursor += count
        for cover in covers:
            if j in cover["chosen"]:
                cover["weight"] += weight
                cover["covered"].update(map(int, elements))
        if dual is not None:
            price = sum(dual[int(e) - 1] for e in elements)
            # Choose a denominator ensuring price/denominator <= weight
            # for EVERY original candidate set, with no floating rounding.
            denominator = max(denominator, (price + weight - 1) // weight)
    assert cursor == len(raw), "trailing or missing input"
    checked = []
    for cover in covers:
        assert len(cover["covered"]) == rows, "uncovered element"
        assert cover["weight"] == cover["event"]["weight"]
        checked.append(dict(branch=cover["branch"], weight=cover["weight"],
                            set_count=len(cover["chosen"]),
                            discovery_seconds=cover["event"]["elapsed_seconds"]))
    output = dict(instance=name, instance_sha256=digest, covers=checked)
    if dual is not None:
        numerator = sum(dual)
        assert numerator > 688 * denominator
        assert checked[1]["weight"] == 689
        output["exact_dual_certificate"] = dict(
            numerator=numerator, denominator=denominator,
            value_approx=numerator / denominator,
            nonnegative_integer_dual_numerators=dual,
            every_candidate_constraint_verified=True,
            exceeds_688_by_integer_comparison=True,
            certified_integral_optimum=689)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path,
                        default=ROOT / "experiments/data_sources/orlib")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = [verify_instance(name, args.data_dir) for name in NAMES]
    for row, expected in zip(report, EXPECTED):
        assert tuple(c["weight"] for c in row["covers"]) == expected
    rows = json.loads((RESULTS / "large_wsc_k_sensitivity_v1" /
                       "portfolio_summary.json").read_text())
    rows = [r for r in rows if r["instance"] in NAMES]
    assert len(rows) == 36
    improving = sum(r["improvement_over_k200_baseline"] > 0 for r in rows)
    assert improving == 13
    initial = dict(zip(NAMES, (818, 1075, 1213, 1719)))
    for k, expected in ((200, 4812), (500, 4821), (1000, 4816)):
        aggregate = sum(min(initial[name], *(r["decomposed_weight"] for r in rows
                            if r["instance"] == name and r["k"] == k))
                        for name in NAMES)
        assert aggregate == expected, (k, aggregate)
    assert sum(min(initial[name], *(r["decomposed_weight"] for r in rows
                     if r["instance"] == name)) for name in NAMES) == 4811
    if args.output:
        if args.output.exists():
            raise SystemExit("Refusing to overwrite existing verification report")
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n")
    for row in report:
        print(row["instance"], [(c["branch"], c["weight"]) for c in row["covers"]])
        if "exact_dual_certificate" in row:
            c = row["exact_dual_certificate"]
            print("exact rational lower bound:", c["numerator"], "/", c["denominator"],
                  "> 688; integral optimum =", c["certified_integral_optimum"])
    print("Saved-response audit: 36 calls, 13 improving; aggregate cover weights verified.")


if __name__ == "__main__":
    main()
