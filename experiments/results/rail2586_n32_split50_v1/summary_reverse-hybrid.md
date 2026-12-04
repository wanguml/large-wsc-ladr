# Decomposition-guided local-search ablation

Positive advantage means that the accepted LLM-refined decomposition led to a lighter downstream cover under the matched continuation allowance.

The strict columns use the declared 600-second checkpoint.  Terminal columns include the incumbent returned after solver-shutdown overhead.

| Instance | Method | Original start | Refined start | Original at 600 s | Refined at 600 s | Original terminal | Refined terminal | Strict winner | Terminal winner |
|---|---:|---:|---:|---:|---:|---:|---:|---|---|
| rail2586 | LNS then RILP | 1075 | 1068 | 997 | 986 | 997 (304.961 s) | 986 (550.209 s) | refined | refined |

Across the 1 matched comparisons, the refined branch wins 1; aggregate final weights are 997 (original) and 986 (refined).
The refined branch wins 1 comparisons by terminal incumbent when shutdown overhead is included.
