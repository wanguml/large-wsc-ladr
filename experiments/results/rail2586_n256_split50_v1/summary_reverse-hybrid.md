# Decomposition-guided local-search ablation

Positive advantage means that the accepted LLM-refined decomposition led to a lighter downstream cover under the matched continuation allowance.

The strict columns use the declared 600-second checkpoint.  Terminal columns include the incumbent returned after solver-shutdown overhead.

| Instance | Method | Original start | Refined start | Original at 600 s | Refined at 600 s | Original terminal | Refined terminal | Strict winner | Terminal winner |
|---|---:|---:|---:|---:|---:|---:|---:|---|---|
| rail2586 | LNS then RILP | 1108 | 1103 | 996 | 978 | 996 (305.012 s) | 978 (104.970 s) | refined | refined |

Across the 1 matched comparisons, the refined branch wins 1; aggregate final weights are 996 (original) and 978 (refined).
The refined branch wins 1 comparisons by terminal incumbent when shutdown overhead is included.
