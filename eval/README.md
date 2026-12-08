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
Here, "alerts" includes **any finding**, not just high-severity findings.
The CLI defaults to `--fail-on medium`; the subsequently packaged Action
defaults to `high`. The benchmark measures neither a high-only gate nor
combined schema-plus-detector gating.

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

### Post-hoc localization and provenance (no rescoring)

From a full-history checkout with the engine and `requirements-dev.txt`
dependencies installed:

```sh
detector/engine-py/.venv/bin/python -m eval.analyze_phase3
```

The command verifies all available original artifact checksums, frozen
catalog/schema hashes and the schema-validation dependency versions. It
derives localization from saved findings and mutation plans, reconciles the
original decision rows, and revalidates saved payloads for the seven Strict
OpenAPI catches. It never fits/scores the detector or starts Docker.
The original CSVs, manifest, reports and checksum inventory remain unchanged.

| Derived file | Contents |
|---|---|
| `localization.csv` / `localization-summary.json` | Rates, counts and exposed denominators by N and stratum; JSON includes definitions and provenance |
| `localization-details.csv` | Per-fault/N mutated, flagged, missing and extra target-boundary paths |
| `subtle-faults.csv` | Fourteen subtle cases at each N: exact mutation parameters, changed-response count, detection, localization and related-check diagnostics |
| `strict-faults.csv` / `strict-constraints.csv` | Seven recorded strict catches at each N, with actual validation keywords, bounds/enums/formats and payload paths |
| `PROVENANCE.md` | Archival commit, CSV SHA-256 pins, execution-source limitations and reproduction command |

The denominator is exposed faults, not detected faults or requests.
`L_boundary` requires a finding at the injected boundary. `L_field` requires
**exact set equality** between finding paths there and the mutation write-set.
`L_exact` requires both; it equals `L_field` by construction under this
boundary-qualified definition. Separate all-path coverage permits additional
diagnostic paths; the legacy `target_localized` column checks only overlap.

At N=50/100/500, boundary hits are 27/31/33 of 50; exact field-set hits
are 19/20/19 of 50. All detected cases cover every mutated path.
Strict equality penalizes unchanged context in conditional/invariant findings,
so its decrease at N=500 is not a decrease in mutated-path coverage.
These are descriptive post-hoc results from the same development seed, not
new independent experiments or a measure of uniquely identifying the cause.

The execution Git SHA was not recorded. The pinned **archival** commit matches
55 of 66 recorded source hashes; six files differ and five generated metadata
files are absent. Do not equate that commit with the execution snapshot.
See [the full provenance record](results/phase3-v1/PROVENANCE.md).

### Timing interpretation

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

## Five-seed positive replication

The additional experiment uses **four predeclared new positive seeds**, plus
the original seed `20261206`, at N=500 only. From the repository root:

```sh
detector/engine-py/.venv/bin/python -m eval.run_multiseed \
  --output-dir eval/results/reproduction-multiseed-1
```

Docker must be available; the output directory must be new. The runner owns
one isolated Compose project at a time and removes only its own resources.
`--context NAME` and `--port-base 19080` select the Docker context and three
localhost ports per seed, with disjoint ranges offset by ten. Each new seed
captures a fresh baseline and all fifty faults
over HTTP, with the original wire-equivalence and downstream assertions.
It does not generate detector inputs by offline mutation.

New seeds are the first 64 bits of
`SHA256("semdrift-phase3-positive-replication-v1|i")` modulo `2^63`,
for i=0..3, declared before running:

| Label | Positive seed |
|---|---:|
| S0 (original saved run) | 20261206 |
| S1 | 7835697123482957907 |
| S2 | 7837949960370253796 |
| S3 | 3793187274002290557 |
| S4 | 6608867555626306183 |

These are distinct and disjoint from the twenty benign seeds. No seed is
selected, retried, or dropped because of its detection outcome. Incomplete
experiments remain marked failed and do not produce a five-seed summary.
Workload independence is a generator assumption, not independent fault
mechanisms or independent applications.

**Shared controls:** every seed's precision/recall/F1 uses the same original
twenty benign decisions. These controls are verified against frozen hashes,
not recaptured or rescored. This is **20 negative trials, not 100**.
All-stratum metrics reuse those same controls; their counts must not be added.
Precision and F1 depend on the synthetic prevalence, and seed-level metrics
are correlated through shared negatives and related faults.

The N=500 runner calls the same `fit_baselines` and `evaluate` functions as
the original harness. A guard checks the frozen configuration, installed
numerical dependencies, loaded scoring-core bytes, and catalog, schema,
service, and proxy sources (46 source files). CLI/serialization helpers and
the evaluation wrapper have post-run packaging/orchestration changes; the
original execution-source gap remains documented in `phase3-v1/PROVENANCE.md`.
No thresholds, mutation definitions, or semantic service inputs are altered.
Full working-tree source hashes, checkout HEAD/dirty status, and image IDs
are recorded for new runs; a dirty HEAD is not an exact execution revision.

| File in `phase3-multiseed/` | Contents |
|---|---|
| `manifest.json` | Predeclared seeds, frozen configuration, protected source hashes, control provenance, completion status |
| `multiseed-summary.csv` | Per-seed and aggregate detector/stratum metrics; `scope=aggregate` uses metric columns for means plus `_std`, `_min`, `_max` |
| `multiseed-summary.json` | The same metrics, definitions, and per-fault stability |
| `per-seed-faults.csv` | Exposure, detection, and target-boundary/path outcomes for each seed/fault/detector |
| `per-fault-stability.csv` | Detection frequency across exposed seeds; SemDrift boundary, exact-field, and coverage counts |
| `seed-*/` | Live captures, profiles, reports, decisions, explicit copies of shared negative decisions, and per-run provenance |
| `artifact-sha256.json` | Final result/input checksums; private Compose logs remain Git-ignored |

Standard deviation is the **sample** standard deviation (`ddof=1`) over five
seeds; min/max are observed ranges, not confidence intervals. Denominators
remain exposed faults. Undefined values stay null/blank, and inconclusive
decisions remain explicit. Localization uses the Phase A definitions.
New runs record timing, but the paper's 1.72/3.26 ms values remain the
**original** benign shared-host measurements, not replicated latency claims.

### Recorded replication results

All five seeds expose all fifty faults. Each SemDrift run has TP=33, FN=17,
FP=0, TN=20, recall 0.660 and F1 0.7951807228915663. Across seeds, recall
mean/sample-SD/min/max are 0.660/0/0.660/0.660; F1 values are identical,
with mean 0.7951807228915663 and sample SD 0. The same 33 fault IDs alert
in every run: 32/34 clear, 1/14 subtle, and 0/2 observability-bound.
Boundary localization and full mutation-path coverage remain 33/50,
and exact field-set equality remains 19/50. The 14 contextual-superset
detections are stable across seeds.

Strict OpenAPI retains recall 0.140 and F1 0.24561403508771928; permissive
validation retains recall/F1 0. Zero observed binary-decision dispersion
is a result for this fixed catalog and generator, not evidence of zero
uncertainty. Baseline monetary, risk and timestamp populations differ in
all five seeds; the saved traces were not duplicated or replay-mutated.

To rederive summaries from a completed capture without new HTTP traffic:

```sh
detector/engine-py/.venv/bin/python -m eval.run_multiseed \
  --output-dir eval/results/phase3-multiseed --summarize-only
```

`--resume` can recover a failed orchestration when completed seeds verify
and no partial directory exists for an unfinished seed. Completed captures
are neither rerun nor replaced, and prior failures/source hashes remain in
the manifest's attempt history. The recorded replication encountered an
inter-seed port-preflight collision after its first new seed completed.
Recovery uses disjoint port ranges; it does not change seeds, faults, or
thresholds, or retry based on a detection outcome.
