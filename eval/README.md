# Phase 3: live evaluation protocol

Run from the repository root with the engine environment installed and a local
Docker engine available:

```sh
detector/engine-py/.venv/bin/python -m eval.run_benchmark \
  --output-dir eval/results/reproduction-1
```

The output directory must be new. `--context NAME` selects a local Docker
context without changing the active context; `--port-base 19080` selects another
three-port localhost range. The runner refuses to adopt existing Compose
resources, builds/tests images, waits for healthchecks, and removes only its own
containers, network and private capture volume. Exported results remain.
Expect several minutes of sequential HTTP traffic plus container startup.

## Frozen design

The catalog contains **50 scenarios: ten per category**, with **34 clear,
14 subtle and two observability-bound** cases. These span **24 declared
mechanism families**, not 50 independent mechanisms or production bugs.
Seven scenarios have strict-invalid changed payloads; all fifty are
permissive-valid. Sparse scenarios use deterministic hash selection, without
retrying until a fault is exposed or detected.

`manifest.json` is written before collecting results. It records the unchanged
engine thresholds, all seeds, catalog strata/families/strict tags, source hashes,
package versions and platform. Running images are subsequently recorded by ID
and available registry digests. Source changes during evaluation invalidate the
run. Image tags and some transitive dependencies still lack release-grade
locks; the manifest is provenance, not a claim of bit-for-bit reproducible
timings across machines.

| Experiment | Workload |
|---|---|
| Positive baseline | Seed 20261206, IDs 1..500 |
| Positive candidates | Each of 50 faults, IDs 501..1000, same positive seed |
| Benign controls | 20 distinct seeds, each with its own baseline 1..500 and candidate 501..1000 |
| Sample sizes | Prefixes N=50, 100, 500 of each live capture |

This performs **91 captures of 500 quotes**, each paired with an unproxied
control request: 45,500 proxied and 45,500 direct requests. All fault mutations
occur inline over real HTTP before downstream consumption. The Python replay
executor is only an independent assertion oracle, never the source of a
detector input. Captured order bodies must equal the actual ML requests, and
downstream predictions must agree with the client-visible quote.

Prefixes avoid redundant traffic because per-response mutations are stateless
and keyed by payload values, not request counters. Sample sizes are consequently
**correlated**, not independent experiments. Benign seeds are SHA-256-derived
signed-64-bit integers from a separate fixed namespace; no seed is selected or
discarded based on its result. Independence is a modeling assumption for the
synthetic seeded generator, not evidence about real deployments.

## Comparable decisions and honest denominators

All three detectors receive the **same pseudonymized response payloads** at
all three boundaries. The static baselines perform runtime validation against
the frozen permissive or strict OpenAPI-referenced JSON Schemas. Strict
date-time checks use the explicitly installed `rfc3339-validator`.
This is not `oasdiff` spec comparison.

A CI decision is one alert if **any boundary** alerts. Responses and correlated
boundaries are not independent classification/FPR trials. SemDrift target-path
localization is reported separately; labels, mutation plans, seed identities,
request IDs and paired control responses never enter its profiles or scorer.

- Primary precision/recall/F1 use exposed fault runs and the 20 benign runs at
  each N. A sparse attempt with zero changed responses is **unexposed**, not a
  detector false negative. The separate planned-run detection rate includes all
  50 attempted scenarios so low-exposure sensitivity remains visible.
- Overall, observable-only, per-category and clear/subtle/bound tables are
  exported. Category tables reuse the same benign controls; never sum their
  negative counts. Precision depends on this artificial benchmark prevalence.
- Precision is null/blank when no alerts occur. Inconclusive reports are
  explicit nonalerts, conservatively counted as positive misses, never
  relabeled clean negatives. Small-sample checks can lack conditional support:
  the engine's fixed minimum is 50 observations per category.
- FPR is the proportion of **20 independent-seed deployment pairs** with an
  alert at each N. Two-sided 95% Wilson score intervals are reported. Even
  0/20 has an upper limit of approximately **16.11%**, not zero.
  These intervals are pointwise, not simultaneous bounds across all N/detectors.
- Detector thresholds were not fitted or retuned against Phase 3 outcomes.
  The positive seed and first twelve faults are already development data.

## Observability bound

The gateway adds two separately hash-keyed fair binary buckets. Their external
routing/audit meanings are part of the evaluator's consumer contract, not
observable payload context. Swapping either bucket preserves the full joint
population law **under the ideal independent-uniform hash-draw model**. An
unpaired black-box statistical detector then has no additional power beyond
its false-alarm rate. Finite samples can still produce chance alerts; a missed
fault is not the definition of this bound.

This is an idealized population argument, not a theorem about a fixed finite
SHA-256 lookup table. A source-aware observer with paired IDs, the generator
mapping, or an external routing oracle has additional information and falls
outside the bound. The two cases share a mechanism family. The reference app
does not execute physical routing/audit-policy side effects.
Fairness means balance in the population law, not artificially forcing equal
counts in every finite sample. Such sampling noise is allowed and must not be
mistaken for identification of the hidden meaning swap.

## Outputs and timing

| File | Contents |
|---|---|
| `manifest.json` | Frozen protocol, source/configuration provenance, seeds, image IDs, completion state |
| `decisions.csv` | 630 detector/run/N decisions, exposure, localization, validation rejection counts and evaluation times |
| `metrics.csv` | Confusion counts, precision/recall/F1, undefined values and exposure-aware denominators |
| `fpr.csv` | Nine detector/N rows with run-level FPR and Wilson intervals |
| `latency.csv` | Per-candidate/N paired client overhead and engine/static evaluation times |
| `latency-summary.csv` | Median of run-level latency statistics, not pooled request quantiles |
| `summary.json` | Machine-readable summary tables and interpretation rules |
| Per-run directories | Sanitized traces, request-level timings, exposure masks, profiles and drift reports |

Raw `compose.log` files remain local because they contain absolute workstation
paths. The recorded artifact-checksum manifest retains the original log's hash
as provenance; a public-checkout audit should skip that unavailable file rather
than rewrite the frozen manifest. All quantitative result tables and captured
benchmark traces remain included.

Client deltas measure the **entire three-proxy chain**, including JSONL I/O,
socket delivery and network noise. Direct/proxied order alternates per request.
No warmup samples are discarded. Faulted deltas can include changed downstream
work; benign deltas are the cleaner instrumentation-overhead control.
Negative deltas are retained.
The development run uses a shared macOS host, Linux ARM64 containers in a
four-vCPU/8-GiB VM, and a host Python engine. Its `environment.json` records that
scope; the host is not a dedicated performance-testing machine.

Engine fit/score timings exclude report serialization and trace decoding.
Positive candidates reuse one fitted baseline per N; their associated fit-time
column is not fifty independent profiling measurements.
Static validation timing is recorded separately. Full capture wall time is
for 500 paired requests, including controller work and activation—not an
independently executed N=50/100 CI run. The whole harness wall time, including
build and cleanup, is recorded in the manifest.

## Threats to validity

**pseudonymization, not universal anonymity**

Exact synthetic numeric/time features and known enum values remain visible.
Default-deny projection and experiment-scoped HMAC tokens do not make arbitrary
production data anonymous.

These are synthetic, related fault families with declarative consumer oracles,
one positive seed and only twenty benign seeds. No empirical production-fault
provenance, independent threshold calibration, cross-platform replication or
related-work novelty claim is established. Static baselines have no false
alarms on schema-valid controls by construction. High-cardinality strings,
unlearned invariants, sparse exposure and conditional sample-support limits
constrain statistical detection. Tokenization can suppress or introduce string-
format evidence; the results apply to this capture policy. Local timing measurements are not production
latency guarantees or a held-out publication result.
