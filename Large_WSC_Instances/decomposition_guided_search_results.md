# Matched decomposition-to-local-search results

The v2 experiment preserves the assembled original and LLM-refined
decomposition covers and gives each one the same 600-second local LNS and
restricted ILP (RILP) continuation.  The latency and cost of the three calls used
to select each refined decomposition are recorded separately.

| Instance | Method | Original start | Refined start | Original at 600 s | Refined at 600 s | Original terminal | Refined terminal |
|---|---:|---:|---:|---:|---:|---:|---:|
| `rail2536` | LNS | 818 | 816 | 702 | **701** | 702 (28.213 s) | **701** (74.416 s) |
| `rail2536` | RILP | 818 | 816 | 691 | 691 | 691 (180.554 s) | **690** (600.326 s) |
| `rail2586` | LNS | 1,075 | 1,068 | **978** | 986 | **978** (185.177 s) | 986 (367.522 s) |
| `rail2586` | RILP | 1,075 | 1,068 | **993** | 1,068 | **993** (485.410 s) | 1,068 (0.000 s) |
| `rail4284` | LNS | 1,213 | 1,212 | 1,091 | 1,091 | 1,091 (186.457 s) | 1,091 (186.625 s) |
| `rail4284` | RILP | 1,213 | 1,212 | **1,110** | 1,212 | **1,110** (488.317 s) | 1,212 (0.000 s) |
| `rail4872` | LNS | 1,719 | 1,716 | 1,581 | **1,580** | 1,581 (189.704 s) | **1,580** (189.905 s) |
| `rail4872` | RILP | 1,719 | 1,716 | 1,598 | **1,597** | 1,598 (524.706 s) | **1,597** (589.054 s) |

At the strict 600-second checkpoint, the refined branch wins three of eight
comparisons, ties two, and loses three.  By terminal incumbent, it wins four,
ties one, and loses three.  The `rail2536` refined RILP returns weight 690 at
600.326 seconds; the additional 0.326 seconds is solver-shutdown overhead.

Taking the better of LNS and RILP per instance, terminal
weights are 691 versus 690 on `rail2536`, 978 versus 986 on `rail2586`, 1,091
versus 1,091 on `rail4284`, and 1,581 versus 1,580 on `rail4872`, where each
pair is original versus refined.  The aggregate is 4,341 versus 4,347.  Thus,
LLM-assisted decomposition helps downstream local optimization on some
instances but is not uniformly superior or better in aggregate under this
protocol.

## Sequential RILP--LNS follow-up

The follow-up gives each original and LLM-refined decomposition the same
600-second local allowance: RILP receives the first 400 seconds, and LNS is
warm-started from the lightest verified RILP incumbent for the remaining 200
seconds.  LNS tests three deterministic neighborhoods, each receiving one
third of the remaining time.  The output is the lightest verified incumbent
seen before, during, or after either stage.

| Instance | Original start | Refined start | Original at 600 s | Refined at 600 s | Original terminal | Refined terminal |
|---|---:|---:|---:|---:|---:|---:|
| `rail2536` | 818 | 816 | 690 | 690 | 690 | 690 |
| `rail2586` | 1,075 | 1,068 | **1,001** | 1,068 | 1,000 | **994** |
| `rail4284` | 1,213 | 1,212 | 1,096 | **1,095** | 1,096 | **1,095** |
| `rail4872` | 1,719 | 1,716 | **1,568** | 1,597 | **1,563** | 1,597 |

At the strict 600-second checkpoint, the refined branch wins one comparison,
ties one, and loses two; aggregate weights are 4,355 for the original branch
and 4,450 for the refined branch.  At termination, including solver-shutdown
overhead, it wins two, ties one, and loses one; aggregate weights are 4,349
and 4,376.  Thus, the sequential schedule can improve a time-limited RILP
incumbent, but the accepted LLM refinement does not provide a uniform or
aggregate advantage under this fixed allocation.

Because video playback overlapped the first `rail2536` execution, that
instance was independently repeated while the laptop was idle.  Both branches
again reached weight 690.  The original branch first reached it at 471.684
seconds and the refined branch at 431.845 seconds, so the refined decomposition
reached the same terminal weight 39.839 seconds earlier in the controlled
replication.

This is a new protocol rather than a modification of the completed v2
experiment:

```bash
caffeinate -i .venv-highs/bin/python \
  experiments/large_wsc_decomposition_guided_search.py run \
  --protocol Large_WSC_Instances/decomposition_guided_hybrid_protocol.json \
  --output-root experiments/results/large_wsc_decomposition_guided_hybrid_v1 \
  --method hybrid
```

The eight local runs make no LLM or other paid calls.  After completion,
generate the matched summary with:

```bash
.venv-highs/bin/python \
  experiments/large_wsc_decomposition_guided_search.py summarize \
  --protocol Large_WSC_Instances/decomposition_guided_hybrid_protocol.json \
  --output-root experiments/results/large_wsc_decomposition_guided_hybrid_v1 \
  --method hybrid
```

## LNS--RILP ordering follow-up

The reverse-order sensitivity analysis gives LNS up to 200 seconds and then
warm-starts RILP from its lightest verified incumbent for the remainder of
the same 600-second allowance, nominally 400 seconds.  Before RILP begins,
its ranked candidate pool is rebuilt so that every set introduced by LNS and
retained in the incumbent is included.  Unused LNS time remains available to
RILP.

| Instance | Original start | Refined start | Original at 600 s | Refined at 600 s |
|---|---:|---:|---:|---:|
| `rail2536` | 818 | 816 | 690 | **689** |
| `rail2586` | 1,075 | 1,068 | 1,000 | **986** |
| `rail4284` | 1,213 | 1,212 | 1,124 | **1,095** |
| `rail4872` | 1,719 | 1,716 | **1,591** | 1,597 |

The refined branch wins three of four matched comparisons and has aggregate
weight 4,367, versus 4,405 for the original branch.  On `rail2536`, LNS first
reduces the refined cover from 816 to 701; the rebuilt 100,000-column RILP
then returns weight 689 after 231.451 seconds and proves that value optimal
over its pool.  Independent verification confirms that the 421 selected sets
cover all 2,536 elements and have total weight 689.  The full LP is certified
at 688.399223, and every set weight is either 1 or 2, so every integral cover
has weight at least 689.  The returned cover is therefore globally optimal
and improves the 2019 reference weight 690.

### Certified global optimum on `rail2536`

The decisive certificate combines a lower and an upper bound.  The
solver-certified optimum of the full-instance LP relaxation is 688.399223, so
integrality of all set weights implies that every integral cover weighs at
least 689.  The independently verified 421-set cover supplies the matching
upper bound of 689.  Hence the optimum of the original, unrestricted
`rail2536` instance is exactly 689; restricted-pool optimality alone is not
used to make this global claim.  The matched original-decomposition branch
returns 690, so the result records the effect of the accepted LLM decomposition
change on the subsequent LNS--RILP computation rather than attributing the
final cover directly to the LLM.

Run all eight local branches with:

```bash
caffeinate -i .venv-highs/bin/python \
  experiments/large_wsc_decomposition_guided_search.py run \
  --protocol Large_WSC_Instances/decomposition_guided_reverse_hybrid_protocol.json \
  --output-root experiments/results/large_wsc_decomposition_guided_reverse_hybrid_v1 \
  --method reverse-hybrid
```

After completion, generate the summary with:

```bash
.venv-highs/bin/python \
  experiments/large_wsc_decomposition_guided_search.py summarize \
  --protocol Large_WSC_Instances/decomposition_guided_reverse_hybrid_protocol.json \
  --output-root experiments/results/large_wsc_decomposition_guided_reverse_hybrid_v1 \
  --method reverse-hybrid
```
