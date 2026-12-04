#!/usr/bin/env python3
"""Export an allowlisted, local-only LADR artifact. Never uploads or calls models."""
from __future__ import annotations
import argparse
import ast
import hashlib
import json
from pathlib import Path
import re
import shutil

ROOT = Path(__file__).resolve().parents[1]
RESULT_ROOTS = (
    "large_wsc_panel_full_lp_v2", "large_wsc_k_sensitivity_v1",
    "large_wsc_decomposition_guided_reverse_hybrid_v1", "railway_full_lp_certified",
    "large_wsc_rail2586_n64_v1", "large_wsc_rail2586_n256_v1",
    "rail2586_n32_split50_v1", "rail2586_n256_split50_v1",
)
SCRIPTS = (
    "large_wsc_instances", "large_wsc_panel", "large_wsc_k_sensitivity",
    "large_wsc_deadline_search", "large_wsc_decomposition_guided_search",
    "large_wsc_block_scale", "large_wsc_rail2586_followup",
    "railway_column_generation_lp", "railway_full_lp", "railway_milp_benchmark",
    "verify_large_wsc_artifact", "prepare_large_wsc_artifact",
)
SECRET = re.compile(r"(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|sk-ant-[A-Za-z0-9_-]{20,}|sk-proj-[A-Za-z0-9_-]{20,})")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    target = args.output.resolve()
    if target.exists():
        raise SystemExit("Output must not already exist; existing files are never replaced")
    files = set()
    pending = list(SCRIPTS)
    while pending:
        name = pending.pop()
        path = ROOT / "experiments" / (name + ".py")
        if path in files or not path.exists():
            continue
        files.add(path)
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                pending.append(node.module.split(".")[0])
            elif isinstance(node, ast.Import):
                pending.extend(a.name.split(".")[0] for a in node.names)
    for name in RESULT_ROOTS:
        directory = ROOT / "experiments/results" / name
        if directory.exists():
            files.update(p for p in directory.rglob("*")
                         if p.is_file() and p.suffix in {".json", ".csv", ".txt", ".md"})
    # Only named manuscript protocols/provenance; no drafts or compiled papers.
    docs = ROOT / "Large_WSC_Instances"
    files.update(p for p in docs.glob("*.json"))
    files.update(p for p in docs.glob("*provenance.txt"))
    for name in ("REPRODUCIBILITY.txt", "decomposition_guided_search_results.md"):
        if (docs / name).exists():
            files.add(docs / name)
    extra = (
        "experiments/results/railway_milp/rail507_highs_warm_t300.json",
        "experiments/results/railway_milp/rail516_highs_t10.json",
        "experiments/results/railway_milp/rail582_highs_t60.json",
        "experiments/results/railway_milp/rail2586_highs_warm_t60.json",
        "experiments/results/railway_milp/rail4284_highs_warm_t60.json",
        "experiments/results/railway_milp/rail4872_highs_warm_t60.json",
        "experiments/results/railway_full_lp/rail2536_model_case.json",
        "experiments/results/large_wsc_decomposition_guided_search_v2/original/lns/rail2586.json",
    )
    files.update(ROOT / p for p in extra if (ROOT / p).exists())
    target.mkdir(parents=True)
    manifest = []
    for source in sorted(files):
        if source.is_symlink():
            raise SystemExit("Symlink not permitted: " + str(source))
        raw = source.read_bytes()
        text = raw.decode("utf-8")
        if SECRET.search(text):
            raise SystemExit("Possible credential; inspect locally: " + str(source))
        # Model prompts remain byte-identical so recorded prompt hashes still work.
        # JSON result metadata can contain local paths, which are made portable.
        if source.suffix == ".json":
            text = text.replace(str(ROOT), ".").replace(str(Path.home()), "<HOME>")
            raw = text.encode("utf-8")
        relative = source.relative_to(ROOT)
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(raw)
        manifest.append(dict(path=str(relative), bytes=len(raw),
                             sha256=hashlib.sha256(raw).hexdigest(),
                             source_sha256=hashlib.sha256(source.read_bytes()).hexdigest()))
    shutil.copy2(docs / "REPRODUCIBILITY.txt", target / "README.txt")
    # Pin only packages needed for local verification and archived solver scripts.
    (target / "requirements.txt").write_text("numpy==2.5.4\nhighspy==1.15.1\n")
    data = []
    for source in sorted((ROOT / "experiments/data_sources/orlib").glob("rail*.txt")):
        data.append(dict(name=source.name, bytes=source.stat().st_size,
                         sha256=hashlib.sha256(source.read_bytes()).hexdigest()))
    (target / "DATA_SOURCES.json").write_text(json.dumps({
        "download_page": "https://people.brunel.ac.uk/~mastjjb/jeb/orlib/scpinfo.html",
        "data_directory": "experiments/data_sources/orlib",
        "redistribution": "Original benchmark files not included; obtain from OR-Library.",
        "instances": data}, indent=2) + "\n")
    (target / "MANIFEST.json").write_text(json.dumps({
        "files": manifest, "metadata_redaction": "Local absolute paths replaced in JSON only.",
        "scope": "Archival source records include earlier calls; manuscript subset is defined in README.",
        "exported_locally": True}, indent=2) + "\n")
    print(f"Prepared {len(manifest)} allowlisted files, "
          f"{sum(row['bytes'] for row in manifest)/1e6:.1f} MB at {target}")
    large = [row for row in manifest if row["bytes"] > 90_000_000]
    if large:
        raise SystemExit("Files exceed safe GitHub size: " + str(large))


if __name__ == "__main__":
    main()
