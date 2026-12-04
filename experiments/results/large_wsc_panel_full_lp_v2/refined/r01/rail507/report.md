# AI-Augmented Computation for Large WSC Instances: rail507

- Universe elements: 507
- Candidate sets: 63,009
- Blocks: 32
- LP guide: /Users/jie_wang/Documents/Codex/2026-07-10/i-m-working-on-paper-2/experiments/results/railway_full_lp_certified/rail507_full_lp_t1800.json
- LP guide certified: True
- LP-weighted split penalty: 122.537
- Total deadline: 7200 seconds

| Block | Elements | Raw candidates | Retained candidates | ILP budget | LLM budget | Local weight | Source |
|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | 32 | 22,027 | 22,027 | 181.8s | 270.2s | 9.0 | highs-rd |
| 2 | 31 | 11,275 | 11,275 | 164.8s | 244.7s | 13.0 | highs-rd |
| 3 | 5 | 1,238 | 1,238 | 24.7s | 34.5s | 1.0 | weighted-greedy-rd |
| 4 | 30 | 14,546 | 14,546 | 163.9s | 243.3s | 11.0 | weighted-greedy-rd |
| 5 | 30 | 18,386 | 18,386 | 167.8s | 249.2s | 10.0 | weighted-greedy-rd |
| 6 | 4 | 564 | 564 | 19.0s | 26.0s | 1.0 | weighted-greedy-rd |
| 7 | 32 | 13,592 | 13,592 | 173.3s | 257.4s | 12.0 | highs-rd |
| 8 | 31 | 10,986 | 10,986 | 164.4s | 244.1s | 12.0 | highs-rd |
| 9 | 30 | 14,257 | 14,257 | 163.6s | 242.8s | 11.0 | highs-rd |
| 10 | 32 | 23,683 | 23,683 | 183.1s | 272.1s | 11.0 | highs-rd |
| 11 | 32 | 13,068 | 13,068 | 172.6s | 256.4s | 13.0 | highs-rd |
| 12 | 32 | 21,707 | 21,707 | 181.6s | 269.8s | 11.0 | highs-rd |
| 13 | 32 | 23,062 | 23,062 | 182.6s | 271.4s | 14.0 | highs-rd |
| 14 | 32 | 17,921 | 17,921 | 178.2s | 264.8s | 14.0 | highs-rd |
| 15 | 32 | 10,240 | 10,240 | 168.3s | 249.9s | 11.0 | highs-rd |
| 16 | 8 | 3,390 | 3,390 | 40.9s | 58.9s | 3.0 | weighted-greedy-rd |
| 17 | 6 | 5,398 | 5,398 | 33.5s | 47.7s | 2.0 | weighted-greedy-rd |
| 18 | 13 | 2,586 | 2,586 | 61.4s | 89.7s | 6.0 | weighted-greedy-rd |
| 19 | 5 | 4,379 | 4,379 | 28.2s | 39.7s | 2.0 | weighted-greedy-rd |
| 20 | 5 | 3,160 | 3,160 | 27.3s | 38.4s | 2.0 | weighted-greedy-rd |
| 21 | 12 | 6,593 | 6,593 | 63.3s | 92.5s | 4.0 | highs-rd |
| 22 | 4 | 4,490 | 4,490 | 23.6s | 32.9s | 1.0 | weighted-greedy-rd |
| 23 | 10 | 3,929 | 3,929 | 50.7s | 73.6s | 4.0 | highs-rd |
| 24 | 4 | 925 | 925 | 20.1s | 27.6s | 2.0 | weighted-greedy-rd |
| 25 | 4 | 1,562 | 1,562 | 21.3s | 29.4s | 2.0 | weighted-greedy-rd |
| 26 | 2 | 9 | 9 | 7.6s | 9.0s | 1.0 | weighted-greedy-rd |
| 27 | 2 | 13 | 13 | 8.0s | 9.5s | 1.0 | weighted-greedy-rd |
| 28 | 3 | 613 | 613 | 15.6s | 21.0s | 2.0 | highs-rd |
| 29 | 6 | 1,397 | 1,397 | 29.0s | 41.0s | 2.0 | weighted-greedy-rd |
| 30 | 3 | 5 | 5 | 8.2s | 9.8s | 4.0 | weighted-greedy-rd |
| 31 | 2 | 2 | 2 | 6.5s | 7.3s | 2.0 | weighted-greedy-rd |
| 32 | 1 | 437 | 437 | 8.4s | 10.0s | 1.0 | weighted-greedy-rd |

## Combined verified cover

- Weight before global reverse deletion: 195
- Weight after global reverse deletion: 192
- Selected sets after reverse deletion: 126
- Covers the full universe: True
- Accepted LLM refinements: 0
- Global WG-RD baseline weight: 210
- Returned weight: 174
- Returned source: supplied-global-incumbent-rd
