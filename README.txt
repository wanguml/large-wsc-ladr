LADR: experimental settings and saved results
============================================

This guide describes the current large-WSC manuscript, not all historical
experiments retained in the working directory. No command below invokes an
LLM, recompiles the paper, or requires payment.

Main comparison
---------------
Instances: rail2536, rail2586, rail4284, rail4872.
K=200,500,1000; first three calls per instance and K: 36 reported calls.
Earlier five-call and seven-instance source archives are preserved for
provenance, but calls 4/5 and the three small instances are excluded from
the manuscript's 36-call total.

The K=200 results come from large_wsc_panel_full_lp_v2; K=500/1000 records
come from large_wsc_k_sensitivity_v1. Each repeated call uses the same
initial partition and query without chained refinements. The K-grid was
expanded after preliminary large-K calls on rail2536 and rail4872. See
crossing_set_summary_cap_provenance.txt for the protocol history.

Table 1: K=200 assembled-cover results, first three responses per instance.
Table 2: large_wsc_decomposition_guided_reverse_hybrid_v1, original/refined,
         reverse-hybrid mode; keep only events recorded at <=600 seconds.
Table 3: K=200 versus per-instance best across the three K settings.
The primary downstream schedule uses 200 seconds LNS followed by RILP
within the remaining overall 600-second allowance, including loading and
pool-construction overhead. Both branches use four solver threads and
pseudorandom seed 1. All three LNS neighborhoods start from the same cover.
Local partition evaluation uses two threads. Caps: n_max=32,
m_max=75000, M=25000; downstream family cap=100000; tau=1e-6,
reduced-cost tolerance=1e-7; global positive-support cutoff=1e-9.
Exact per-run settings, prompts, token usage, recorded dollar costs, cover
indices, and event times are preserved in the JSON records.

The 10-minute comparison is downstream-only, not equal end-to-end time.
All calls used for selection, including unsuccessful calls, must be charged.
The archive preserves terminal records that can slightly exceed 600 seconds;
those do not supersede the strict <=600-second event selection.

Local audit (no new optimization or calls)
----------------------------------------
Use Python 3.12 and install the requirements in a virtual environment.
Obtain the seven railway .txt files from OR-Library:
https://people.brunel.ac.uk/~mastjjb/jeb/orlib/scpinfo.html
Place them under experiments/data_sources/orlib/ and check DATA_SOURCES.json
for the exact file hashes. Original benchmark files are not redistributed.

Run from the artifact root:

python experiments/verify_large_wsc_artifact.py

The checker verifies the original and refined 10-minute covers for all four
instances, using the original integer weights and incidences. It also forms
an exact rational dual certificate for rail2536: it rounds nonnegative dual
coordinates down to integer numerators, chooses a common denominator large
enough to satisfy EVERY candidate-set constraint using integer arithmetic,
and checks that the resulting lower bound exceeds 688. A feasible cover
of integer weight 689 then proves optimality.

This result matches an already reported best-known value, not a new record:
Yelbay, Birbil and Bulbul (2015), DOI 10.3934/jimo.2015.11.575.

Exploratory records
-------------------
rail2586 block caps 64/256 and equal LNS/RILP allocation records are separate
follow-ups. They are not additional replications of the four-instance
primary experiment. A historical 600-second LNS-only rail2586 record is
included solely for the comparison mentioned in the exploratory discussion.

Source scripts can also perform fresh solves and model calls. Do not run
their call/run modes merely to audit saved results. The verify script above
has no model-call or solver path. Timings from fresh solves are not expected
to reproduce exactly across hardware or machine load.

Publication status
------------------
Repository: https://github.com/wanguml/large-wsc-ladr
The repository is a scoped artifact, not a copy of the entire working
directory. MANIFEST.json identifies the exported files and their hashes;
DATA_SOURCES.json identifies the original benchmark files.
Known credential patterns are screened and local absolute paths in JSON
metadata are replaced. Prompts remain unchanged to preserve their hashes.
No credentials, private correspondence, manuscripts, or compiled papers
are intentionally included. No data/code license is assigned automatically.
