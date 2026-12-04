# Decomposition-guided local-search ablation

Positive advantage means that the accepted LLM-refined decomposition led to a lighter downstream cover under the matched continuation allowance.

The strict columns use the declared 600-second checkpoint.  Terminal columns include the incumbent returned after solver-shutdown overhead.

| Instance | Method | Original start | Refined start | Original at 600 s | Refined at 600 s | Original terminal | Refined terminal | Strict winner | Terminal winner |
|---|---:|---:|---:|---:|---:|---:|---:|---|---|
| rail2536 | LNS then R-ILP | 818 | 816 | 690 | 689 | 690 (520.672 s) | 689 (231.451 s) | refined | refined |
| rail2586 | LNS then R-ILP | 1075 | 1068 | 1000 | 986 | 1000 (205.136 s) | 986 (451.394 s) | refined | refined |
| rail4284 | LNS then R-ILP | 1213 | 1212 | 1124 | 1095 | 1124 (142.425 s) | 1095 (73.096 s) | refined | refined |
| rail4872 | LNS then R-ILP | 1719 | 1716 | 1591 | 1597 | 1591 (520.938 s) | 1597 (492.779 s) | original | original |

Across the 4 matched comparisons, the refined branch wins 3; aggregate final weights are 4405 (original) and 4367 (refined).
The refined branch wins 3 comparisons by terminal incumbent when shutdown overhead is included.
