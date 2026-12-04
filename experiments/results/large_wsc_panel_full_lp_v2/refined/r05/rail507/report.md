# AI-Augmented Computation for Large WSC Instances: rail507

- Universe elements: 507
- Candidate sets: 63,009
- Blocks: 32
- LP guide: /Users/jie_wang/Documents/Codex/2026-07-10/i-m-working-on-paper-2/experiments/results/railway_full_lp_certified/rail507_full_lp_t1800.json
- LP guide certified: True
- LP-weighted split penalty: 122.746
- Total deadline: 7200 seconds

| Block | Elements | Raw candidates | Retained candidates | ILP budget | LLM budget | Local weight | Source |
|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | 32 | 22,044 | 22,044 | 181.9s | 270.4s | 9.0 | highs-rd |
| 2 | 26 | 10,676 | 10,676 | 138.3s | 205.0s | 10.0 | highs-rd |
| 3 | 5 | 1,238 | 1,238 | 24.7s | 34.5s | 1.0 | weighted-greedy-rd |
| 4 | 31 | 16,528 | 16,528 | 171.5s | 254.7s | 11.0 | weighted-greedy-rd |
| 5 | 30 | 18,048 | 18,048 | 167.6s | 248.8s | 11.0 | weighted-greedy-rd |
| 6 | 4 | 564 | 564 | 19.0s | 26.0s | 1.0 | weighted-greedy-rd |
| 7 | 32 | 12,383 | 12,383 | 171.7s | 255.1s | 14.0 | highs-rd |
| 8 | 32 | 11,174 | 11,174 | 169.9s | 252.4s | 12.0 | highs-rd |
| 9 | 32 | 14,711 | 14,711 | 174.8s | 259.7s | 12.0 | highs-rd |
| 10 | 32 | 23,683 | 23,683 | 183.2s | 272.3s | 11.0 | highs-rd |
| 11 | 32 | 13,044 | 13,044 | 172.7s | 256.5s | 13.0 | highs-rd |
| 12 | 31 | 20,292 | 20,292 | 175.0s | 260.0s | 11.0 | highs-rd |
| 13 | 32 | 24,257 | 24,257 | 183.6s | 272.9s | 13.0 | highs-rd |
| 14 | 32 | 17,921 | 17,921 | 178.3s | 264.9s | 14.0 | highs-rd |
| 15 | 32 | 10,240 | 10,240 | 168.4s | 250.1s | 11.0 | highs-rd |
| 16 | 7 | 3,034 | 3,034 | 36.0s | 51.5s | 3.0 | weighted-greedy-rd |
| 17 | 6 | 5,398 | 5,398 | 33.5s | 47.8s | 2.0 | weighted-greedy-rd |
| 18 | 13 | 2,586 | 2,586 | 61.5s | 89.7s | 6.0 | weighted-greedy-rd |
| 19 | 5 | 4,379 | 4,379 | 28.2s | 39.8s | 2.0 | weighted-greedy-rd |
| 20 | 5 | 3,160 | 3,160 | 27.3s | 38.4s | 2.0 | weighted-greedy-rd |
| 21 | 12 | 6,593 | 6,593 | 63.3s | 92.5s | 4.0 | highs-rd |
| 22 | 4 | 4,490 | 4,490 | 23.6s | 32.9s | 1.0 | weighted-greedy-rd |
| 23 | 10 | 3,929 | 3,929 | 50.8s | 73.6s | 4.0 | highs-rd |
| 24 | 4 | 925 | 925 | 20.1s | 27.7s | 2.0 | weighted-greedy-rd |
| 25 | 4 | 1,562 | 1,562 | 21.3s | 29.4s | 2.0 | weighted-greedy-rd |
| 26 | 2 | 9 | 9 | 7.7s | 9.0s | 1.0 | weighted-greedy-rd |
| 27 | 2 | 13 | 13 | 8.0s | 9.5s | 1.0 | weighted-greedy-rd |
| 28 | 6 | 1,172 | 1,172 | 28.4s | 40.2s | 2.0 | weighted-greedy-rd |
| 29 | 6 | 1,397 | 1,397 | 29.0s | 41.0s | 2.0 | weighted-greedy-rd |
| 30 | 3 | 5 | 5 | 8.2s | 9.8s | 4.0 | weighted-greedy-rd |
| 31 | 2 | 2 | 2 | 6.5s | 7.3s | 2.0 | weighted-greedy-rd |
| 32 | 1 | 1,936 | 1,936 | 9.2s | 11.3s | 1.0 | weighted-greedy-rd |

## Combined verified cover

- Weight before global reverse deletion: 195
- Weight after global reverse deletion: 192
- Selected sets after reverse deletion: 126
- Covers the full universe: True
- Accepted LLM refinements: 0
- Global WG-RD baseline weight: 210
- Returned weight: 174
- Returned source: supplied-global-incumbent-rd
