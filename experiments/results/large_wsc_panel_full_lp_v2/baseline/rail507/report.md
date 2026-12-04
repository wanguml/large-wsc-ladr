# AI-Augmented Computation for Large WSC Instances: rail507

- Universe elements: 507
- Candidate sets: 63,009
- Blocks: 32
- LP guide: /Users/jie_wang/Documents/Codex/2026-07-10/i-m-working-on-paper-2/experiments/results/railway_full_lp_certified/rail507_full_lp_t1800.json
- LP guide certified: True
- LP-weighted split penalty: 133.627
- Total deadline: 7200 seconds

| Block | Elements | Raw candidates | Retained candidates | ILP budget | LLM budget | Local weight | Source |
|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | 32 | 22,027 | 22,027 | 181.3s | 269.4s | 9.0 | highs-rd |
| 2 | 32 | 11,490 | 11,490 | 169.8s | 252.2s | 13.0 | highs-rd |
| 3 | 5 | 1,238 | 1,238 | 24.6s | 34.4s | 1.0 | weighted-greedy-rd |
| 4 | 32 | 16,107 | 16,107 | 175.8s | 261.1s | 12.0 | highs-rd |
| 5 | 32 | 18,748 | 18,748 | 178.4s | 265.1s | 10.0 | weighted-greedy-rd |
| 6 | 4 | 564 | 564 | 19.0s | 25.9s | 1.0 | weighted-greedy-rd |
| 7 | 32 | 13,592 | 13,592 | 172.8s | 256.6s | 12.0 | highs-rd |
| 8 | 32 | 10,253 | 10,253 | 167.8s | 249.2s | 13.0 | highs-rd |
| 9 | 32 | 15,582 | 15,582 | 175.2s | 260.3s | 12.0 | highs-rd |
| 10 | 32 | 23,683 | 23,683 | 182.5s | 271.3s | 11.0 | highs-rd |
| 11 | 32 | 13,044 | 13,044 | 172.0s | 255.6s | 13.0 | highs-rd |
| 12 | 32 | 21,392 | 21,392 | 180.8s | 268.6s | 10.0 | highs-rd |
| 13 | 32 | 23,062 | 23,062 | 182.1s | 270.6s | 14.0 | highs-rd |
| 14 | 32 | 17,921 | 17,921 | 177.6s | 264.0s | 14.0 | highs-rd |
| 15 | 32 | 10,576 | 10,576 | 168.3s | 250.0s | 12.0 | highs-rd |
| 16 | 7 | 3,034 | 3,034 | 35.9s | 51.4s | 3.0 | weighted-greedy-rd |
| 17 | 6 | 5,398 | 5,398 | 33.4s | 47.6s | 2.0 | weighted-greedy-rd |
| 18 | 12 | 2,574 | 2,574 | 56.9s | 82.9s | 6.0 | weighted-greedy-rd |
| 19 | 5 | 4,379 | 4,379 | 28.1s | 39.6s | 2.0 | weighted-greedy-rd |
| 20 | 5 | 3,160 | 3,160 | 27.2s | 38.3s | 2.0 | weighted-greedy-rd |
| 21 | 10 | 6,165 | 6,165 | 53.1s | 77.1s | 4.0 | weighted-greedy-rd |
| 22 | 4 | 4,490 | 4,490 | 23.5s | 32.8s | 1.0 | weighted-greedy-rd |
| 23 | 9 | 3,241 | 3,241 | 45.1s | 65.1s | 4.0 | highs-rd |
| 24 | 4 | 925 | 925 | 20.1s | 27.6s | 2.0 | weighted-greedy-rd |
| 25 | 4 | 1,562 | 1,562 | 21.2s | 29.3s | 2.0 | weighted-greedy-rd |
| 26 | 2 | 9 | 9 | 7.6s | 9.0s | 1.0 | weighted-greedy-rd |
| 27 | 2 | 13 | 13 | 8.0s | 9.5s | 1.0 | weighted-greedy-rd |
| 28 | 3 | 613 | 613 | 15.6s | 20.9s | 2.0 | highs-rd |
| 29 | 3 | 1,042 | 1,042 | 16.5s | 22.2s | 2.0 | weighted-greedy-rd |
| 30 | 3 | 5 | 5 | 8.2s | 9.8s | 4.0 | weighted-greedy-rd |
| 31 | 2 | 2 | 2 | 6.5s | 7.3s | 2.0 | weighted-greedy-rd |
| 32 | 1 | 437 | 437 | 8.4s | 10.0s | 1.0 | weighted-greedy-rd |

## Combined verified cover

- Weight before global reverse deletion: 198
- Weight after global reverse deletion: 192
- Selected sets after reverse deletion: 124
- Covers the full universe: True
- Accepted LLM refinements: 0
- Global WG-RD baseline weight: 210
- Returned weight: 174
- Returned source: supplied-global-incumbent-rd
