# SemDrift semantic contract engine

Distribution: **`semdrift-contracts`**. Python import and command: **`semdrift`**.
The PyPI name `semdrift` belongs to an unrelated project; do not install that
package expecting this detector. Use a dedicated virtual environment.

This package learns from baseline payloads and compares candidate populations.
It does not load fault catalogs, mutation definitions, evaluator labels, or
service-specific schemas. It is not a capture proxy or a live injector.

## Install and run

Install the published release from PyPI:

```sh
python -m pip install semdrift-contracts
```

Alternatively, install `detector/engine-py` from the
[source repository](https://github.com/DipPansuriya/semdrift) or install a
locally built `semdrift_contracts-*.whl`. The
[release page](https://github.com/DipPansuriya/semdrift/releases) records
published versions; a source checkout does not imply a PyPI release exists.
Python 3.11-3.13 is supported; 3.12 is recommended.

From the repository root, using Python 3.11-3.13 (3.12 recommended):

```sh
python3.12 -m venv detector/engine-py/.venv
detector/engine-py/.venv/bin/python -m pip install -e detector/engine-py -r requirements-dev.txt
detector/engine-py/.venv/bin/python -m unittest discover -s detector/engine-py/tests -v
detector/engine-py/.venv/bin/python -m unittest discover -s tests -v
```

One JSONL trace contains one service/operation boundary:

```json
{"version":"0.1","service":"order-kotlin","operation":"getOrder","status":200,"body":{"subtotal":2500,"tax":200,"total":2700,"risk_score":0.3,"status":"APPROVED"}}
```

The envelope rejects extra metadata, including `oracle` and fault IDs. Minimum
support is 50 records; a single example is not enough to fit a profile.
Operational health traffic and failed HTTP responses must not be mixed into it.
Nested objects and JSON scalars are supported; arrays and empty objects are
explicitly rejected until their semantics are implemented. Missing data is
profiled separately from null. Nonfinite numbers and duplicate JSON keys fail.

```sh
detector/engine-py/.venv/bin/semdrift fit baseline.jsonl --output baseline.profile.json
detector/engine-py/.venv/bin/semdrift score candidate.jsonl \
  --profile baseline.profile.json --output candidate.report.json
```

Exit codes: `0` no findings meeting the selected severity gate, `1` at least
one finding meeting that gate, `2` invalid input or inconclusive support.
Exit 0 is not synonymous with a `no_drift` report when using the high-only gate.
Inconclusive reports are persisted; malformed inputs are
reported on stderr. Profiles/reports are versioned, validated JSON, written
atomically, and include baseline/candidate trace digests. A report contains all
tested checks as well as severity-ranked findings, raw/adjusted p-values,
effect sizes, and the calibration method. No significance test alone establishes
a business-semantic violation.

For CI, select a severity gate and produce Markdown:

```sh
semdrift score candidate.jsonl --profile baseline.profile.json \
  --output candidate.report.json --summary candidate.summary.md --fail-on high
```

The CLI default remains `--fail-on medium` for compatibility (every current
finding blocks). With `high`, medium-only findings remain visible as **DRIFT**
but return 0; high findings return 1. Inconclusive evidence and invalid inputs
still return 2. Markdown is printed and saved, contains no raw payload samples
or category values, escapes payload-derived labels, and limits displayed
findings/diagnostics; the JSON report remains complete.

The repository's composite GitHub Action defaults to `high`. It fits a profile
from the supplied baseline trace, compares the candidate trace, writes a GitHub
job summary, and exposes JSON/Markdown paths. It does not post PR comments or
require a write token. One invocation handles one service/operation boundary;
use separate jobs or a matrix for multiple boundaries.

The Phase 3 evaluation calls the scoring API and counts **any drift at any
boundary**, including medium findings. It does not apply the Action's high-only
gate. Inconclusive benchmark runs remain explicit nonalerts (positive misses),
not clean negatives. Benchmark precision/recall/F1 are not measurements of
high-only CI blocking performance.

## License and citation

Apache-2.0. The source distribution and wheel include the full license.
The repository-root `CITATION.cff` contains software citation metadata.
Version 0.1.0 is archived at
[doi:10.5281/zenodo.24918729](https://doi.org/10.5281/zenodo.24918729).
The DOI identifies a software archive, not a peer-reviewed paper.

## Baseline-only inference

| Feature | Stored or inferred evidence | Comparison |
|---|---|---|
| Numerics | Sample values, mean/std, range, quantiles | KS statistic, calibrated tail bound, Wasserstein/IQR, variance and median ratios |
| Presence/type/null | Missing, null, boolean, number, string counts | Two-sided Fisher exact rate tests |
| Strings | Empty rate and character-shape counts | Fisher exact rate tests; Jensen-Shannon divergence reported |
| Timestamps | RFC 3339 zone/precision patterns, UTC epochs, time-of-day seconds | Pattern changes plus numeric distribution checks |
| Categoricals | Counts for up to 20 distinct values | Baseline categories plus a pooled unseen bucket |
| Conditionals | Numeric samples grouped by sibling enum | Numeric distribution checks within baseline-defined groups |
| Algebra | Sibling `target = left + right` relationships | Inferred only if all baseline rows support them |
| Ordering | Learned temporal ordering; `lower_bound <= prediction <= upper_bound` when those names exist | Candidate invariant violation rates |

Conditional pairs require at least 50 observations per category and baseline
eta-squared >= 0.10. This selects `risk_score | status` without assuming the
names or values of either field. Balanced status swaps leave marginals unchanged
but reverse conditional populations. An independent, balanced enum with an
unchanged full joint distribution remains unobservable; a unit test demonstrates
that bound. Learning the reverse conditional `status | risk_score` via fitted
bins is a future alternative, not a feature claimed here.

Numeric sum discovery is bounded to 12 numeric siblings per object. Profiles
allow up to 64 scalar paths and 10,000 rows by default. Numeric values and
low-cardinality categorical labels are retained exactly: **profiles are not
anonymized or differentially private**. Use only synthetic or separately
approved/de-identified inputs. High-cardinality strings retain format evidence,
not per-value category hypotheses. Ordinary RFC 3339 timestamps are parsed;
leap-second handling is not implemented.

## Fixed initial decision policy

The configuration is serialized in the profile and cannot be changed by the
scoring CLI:

- Family alpha = 0.01, with Holm correction across **all** checks in one boundary.
- Numeric effects require KS >= 0.15 **and** Wasserstein / baseline IQR >= 0.20.
  If IQR is zero, use baseline standard deviation, then max(abs(median), 1).
- Category/type/pattern rate changes require an absolute difference >= 0.10.
- Inferred invariants require a violation rate >= 0.05 and statistical evidence.
- Sparse candidate groups yield explicit diagnostics and an inconclusive result
  unless another adequately supported check already establishes drift.

### KS calibration and numerical robustness

We compute the empirical two-sample KS statistic `D` directly. Instead of
silently switching numerical methods, we report this conservative tail bound:

```text
p_bound = min(1, 4 exp(-2 n m D^2 / (sqrt(n) + sqrt(m))^2))
```

Derivation: under the common-distribution null, apply the triangle inequality
to `||F_n - G_m||`, allocate deviation thresholds in proportion to `sqrt(m)`
and `sqrt(n)`, and union-bound the two one-sample Dvoretzky-Kiefer-Wolfowitz
bounds. This is a conservative p-value upper bound, **not an exact KS p-value**.
It supports ties/discrete values under the usual independent-sampling
assumptions, but sacrifices power. Every numeric check identifies its
`p_value_method` as `dkw_union_bound`; rate checks identify `fisher_exact`.

The initial SciPy asymptotic path emitted numerical warnings on this Mac, and
its exact path also attempted a fallback on nearly identical samples. That
motivated this explicit calibration change, not threshold tuning to the benign
split. The decision thresholds above were unchanged.

Holm does not fix model-selection bias from learned invariants/conditional
pairs, correlated traffic, multiple boundaries, or nonstationary workloads.
These defaults are an initial engineering policy, not a calibrated production
FPR guarantee. Held-out calibration and a broader empirical FPR study remain
required.

## Live baseline collection + offline twelve-fault check

Start the services as described in the root README, then from the repository root:

```sh
detector/engine-py/.venv/bin/python -W error::RuntimeWarning -m benchmark.verify_engine \
  --base-url http://127.0.0.1:8080 --seed 20261206 \
  --output-dir artifacts/phase2-smoke
```

The `--seed` value records the configured Compose seed; it cannot reconfigure a
running service. The harness collects actual gateway responses for IDs 1..1000,
extracts each response boundary, fits IDs 1..500, and scores IDs 501..1000.
It then applies one YAML mutation plan at a time to the latter payloads **offline**.
Every candidate must remain permissive-schema-valid. Strict-schema rejection
counts, changed-response counts, detection, localization, and conditional
enum-swap evidence are recorded. Original per-fault example fixtures also have
independent replay-conformance tests.

Artifacts include traces, profiles, detailed reports, source hashes, dependency
versions, and `summary.json`. The harness exits nonzero for any missed fault,
benign alert, or inconclusive benign boundary; it never adjusts thresholds or
silently discards a run.

For seed 20261206 the observed result is 12/12 offline faults detected/localized
and zero benign alerts on the three correlated boundaries. This is one
deterministic negative split, **not evidence that population FPR is zero**.
The twelve faults and this split are now development regression data, not a
held-out publication evaluation. New seeds, independent workloads, mild effects,
benign format changes, and uncertainty estimates are still necessary.

Live mutation before downstream consumption, HTTP proxy capture and
downstream-propagation validation are deliberately not claimed by this offline
check. Those are implemented separately by `benchmark.verify_live`; see
[`../proxy-ts/README.md`](../proxy-ts/README.md) for reproduction, pseudonymization
scope and proxy/client/engine timing methodology.
