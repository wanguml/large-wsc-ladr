# AI-Augmented Computation for Large WSC Instances: rail507

- Universe elements: 507
- Candidate sets: 63,009
- Blocks: 32
- LP guide: /Users/jie_wang/Documents/Codex/2026-07-10/i-m-working-on-paper-2/experiments/results/railway_full_lp_certified/rail507_full_lp_t1800.json
- LP guide certified: True
- LP-weighted split penalty: 124.251
- Total deadline: 7200 seconds

| Block | Elements | Raw candidates | Retained candidates | ILP budget | LLM budget | Local weight | Source |
|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | 32 | 22,027 | 22,027 | 182.1s | 270.7s | 9.0 | highs-rd |
| 2 | 26 | 10,676 | 10,676 | 138.5s | 205.2s | 10.0 | highs-rd |
| 3 | 5 | 1,238 | 1,238 | 24.7s | 34.6s | 1.0 | weighted-greedy-rd |
| 4 | 31 | 15,333 | 15,333 | 170.4s | 253.1s | 11.0 | weighted-greedy-rd |
| 5 | 31 | 18,204 | 18,204 | 173.3s | 257.5s | 11.0 | highs-rd |
| 6 | 4 | 564 | 564 | 19.0s | 26.1s | 1.0 | weighted-greedy-rd |
| 7 | 32 | 13,233 | 13,233 | 173.1s | 257.2s | 14.0 | highs-rd |
| 8 | 29 | 10,080 | 10,080 | 153.0s | 227.0s | 12.0 | highs-rd |
| 9 | 32 | 14,711 | 14,711 | 175.0s | 260.0s | 12.0 | highs-rd |
| 10 | 32 | 23,683 | 23,683 | 183.4s | 272.6s | 11.0 | highs-rd |
| 11 | 32 | 13,122 | 13,122 | 173.0s | 256.9s | 13.0 | highs-rd |
| 12 | 31 | 20,235 | 20,235 | 175.1s | 260.2s | 11.0 | highs-rd |
| 13 | 32 | 24,257 | 24,257 | 183.8s | 273.3s | 13.0 | highs-rd |
| 14 | 31 | 17,407 | 17,407 | 172.6s | 256.3s | 13.0 | highs-rd |
| 15 | 32 | 10,240 | 10,240 | 168.6s | 250.3s | 11.0 | highs-rd |
| 16 | 8 | 3,539 | 3,539 | 41.2s | 59.3s | 3.0 | weighted-greedy-rd |
| 17 | 6 | 5,398 | 5,398 | 33.5s | 47.8s | 2.0 | weighted-greedy-rd |
| 18 | 13 | 2,586 | 2,586 | 61.5s | 89.8s | 6.0 | weighted-greedy-rd |
| 19 | 5 | 4,379 | 4,379 | 28.2s | 39.8s | 2.0 | weighted-greedy-rd |
| 20 | 5 | 3,160 | 3,160 | 27.3s | 38.5s | 2.0 | weighted-greedy-rd |
| 21 | 12 | 6,593 | 6,593 | 63.4s | 92.6s | 4.0 | highs-rd |
| 22 | 4 | 4,490 | 4,490 | 23.6s | 32.9s | 1.0 | weighted-greedy-rd |
| 23 | 12 | 4,638 | 4,638 | 61.1s | 89.1s | 4.0 | weighted-greedy-rd |
| 24 | 4 | 925 | 925 | 20.1s | 27.7s | 2.0 | weighted-greedy-rd |
| 25 | 4 | 1,562 | 1,562 | 21.3s | 29.4s | 2.0 | weighted-greedy-rd |
| 26 | 2 | 9 | 9 | 7.7s | 9.0s | 1.0 | weighted-greedy-rd |
| 27 | 2 | 13 | 13 | 8.0s | 9.5s | 1.0 | weighted-greedy-rd |
| 28 | 6 | 1,172 | 1,172 | 28.5s | 40.2s | 2.0 | weighted-greedy-rd |
| 29 | 6 | 1,397 | 1,397 | 29.1s | 41.1s | 2.0 | weighted-greedy-rd |
| 30 | 3 | 5 | 5 | 8.2s | 9.8s | 4.0 | weighted-greedy-rd |
| 31 | 2 | 2 | 2 | 6.5s | 7.3s | 2.0 | weighted-greedy-rd |
| 32 | 1 | 437 | 437 | 8.4s | 10.1s | 1.0 | weighted-greedy-rd |

## Combined verified cover

- Weight before global reverse deletion: 194
- Weight after global reverse deletion: 189
- Selected sets after reverse deletion: 122
- Covers the full universe: True
- Accepted LLM refinements: 0
- Global WG-RD baseline weight: 210
- Returned weight: 174
- Returned source: supplied-global-incumbent-rd
