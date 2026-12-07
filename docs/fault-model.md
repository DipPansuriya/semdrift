# Fault model v0.1 (Phase 3 development)

## Scope and research claims

Semantic drift means a change that violates an independently specified consumer
expectation while remaining valid against the **same frozen wire schema**.
Schema validity alone does not establish semantic correctness. Conversely,
OpenAPI/JSON Schema can express ranges, enums, patterns, and timestamp formats;
Pact and application assertions can express meaningful behavioral expectations.
The benchmark must not claim these tools universally miss semantic faults.

The fifty scenarios are synthetic specifications with paired examples.
They are not fifty empirically observed production bugs, independent statistical
samples, or evidence of novelty. A related-work review and real-world fault
provenance remain necessary before making research claims.

### Two static schema baselines

`eval/baselines/permissive.openapi.yaml` and `strict.openapi.yaml` describe
the same three response surfaces using OpenAPI 3.1:

| Baseline | Scalar constraints | Intended interpretation |
|---|---|---|
| Permissive OpenAPI | Standard string/number types; no date-time, range, or enum constraints | Weakly specified wire contract |
| Strict OpenAPI | RFC 3339 `format: date-time`, monetary/latency minimums, risk-score [0,1] bounds, currency/status enums | Stronger scalar wire contract |

Both preserve required keys, nullability, and `additionalProperties: false`.
The shared response definitions live in `benchmark/contracts/`; the strict file
differs only in scalar constraints. Baseline/candidate **use identical specs
within each stratum**. These draft contracts are being extended before release,
not silently changed between the two runs of a comparison.

The evaluation will run runtime payload validation under each OpenAPI schema
and report results separately. RFC 3339 format assertions must actually be
enabled, including their validator dependency. Invalid-date, out-of-range,
invalid-enum, and wrong-type controls guard against a disabled validator.
`oasdiff` remains a separate spec-diff comparator under each stratum; it cannot
inspect a payload merely because the spec is strict.

TIME-001/002 pass permissive validation but fail strict date-time validation:
they are schema-strengthening controls, not evidence that a strict baseline
misses them. TIME-003/004 pass **both** strata: midnight truncation and backwards
update time remain syntactically valid RFC 3339 timestamps. Report strict-valid
and strict-rejected subsets separately instead of hiding them in one recall
number. The fixture tests verify the expected matrix. The initial twelve-fault
offline regression check is described in the engine README; the inline live
check is described in the proxy README. Neither is a publication-grade comparison.

## Catalog and execution boundary

Files in `benchmark/faults/` are validated as JSON-compatible YAML documents
by Draft 2020-12 JSON Schema. Versioning is explicit. Unknown fields and
operators are rejected. No Python, JavaScript, shell, templates, regex execution,
or dynamic expression evaluation are permitted in fault definitions.

Each scenario contains:

| Field | Meaning |
|---|---|
| `id`, `category`, `title` | Stable identity and primary mechanism |
| `target` | Producer, operation ID, and successful HTTP response boundary |
| `application` | All matching candidate responses, one fault per run |
| `mutations` | Declarative changes, evaluated against an immutable original body |
| `oracle` | Evaluator-only labels, affected paths, severity, and consumer expectation |
| `fixtures` | Full baseline/candidate examples; not a traffic generator |

Target registry (implemented by the service stubs):

| Service | Operation ID | Route | Response schema |
|---|---|---|---|
| `order-kotlin` | `getOrder` | `GET /orders/{order_id}` | `$defs/order-kotlin` |
| `ml-python` | `predict` | `POST /predict` | `$defs/ml-python` |
| `gateway-ts` | `getQuote` | `GET /orders/{order_id}/quote` | `$defs/gateway-ts` |

All target responses use HTTP 200 and JSON. Apply mutations **at the producer's
response boundary, before downstream consumption**, not only to a captured
copy. The live injector is an inline HTTP proxy: it parses the producer response,
mutates it, validates it, and serializes the altered body to the real consumer.
This intentionally decouples fault implementation from the three service
languages; it does not simulate changes inside the producer's business logic.
`benchmark/replay.py` remains an independent assertion oracle, not the source of
live traces. OpenAPI baseline documents cover these data routes; operational
`/health` endpoints are not benchmark payloads.

### Execution semantics

1. Validate the catalog before serving traffic. Reject duplicate scenario IDs,
   duplicate YAML keys, aliases, custom tags, non-JSON values, conflicting
   writes, invalid targets, and category/ID mismatches. JSON Schema validates
   structure; these additional checks require catalog-level validation.
2. Select exactly one scenario by explicit ID for a run; baseline runs have no
   active scenario. There is no global enable switch or mutable random sampling
   state. Every matching candidate response is eligible. `sampled_set` selects
   a deterministic subset using a string-valued key and a probability threshold.
   `map_values` may
   leave a response unchanged when its value is not mapped; report exposure and
   actually changed counts separately.
3. Use top-level, nonempty RFC 6901 JSON Pointer tokens only. Decode `~1` as `/`
   and `~0` as `~`. Missing keys, wrong operand types, and nonfinite numbers are
   errors, never implicit insertions, coercions, or skipped faults.
4. Read every operand from the immutable original JSON body. Reject duplicate
   destination paths. Apply writes atomically after evaluating all operations.
   This makes a two-field swap unambiguous and order independent.
5. `scale` multiplies by `factor`; `offset` adds `value`; `set` assigns a JSON
   scalar; `copy` copies the original scalar at `from`. Arithmetic rejects
   booleans. The Python oracle uses decimal arithmetic on stringified numbers;
   the TypeScript injector uses Decimal on parsed finite JSON numbers with
   40-digit working precision. Neither truncates implicitly to integers. This
   version is bounded by the Node numeric representation: unsafe integers are
   rejected, and arbitrary-precision wire numbers are not supported. The fifty
   benchmark scenarios operate within that supported domain.
6. `map_values` uses type-aware scalar equality (`null` is not `"null"` and
   booleans are not numbers). Reject repeated mapping sources. Preserve
   unmatched values because `on_unmapped: keep` is explicit.
7. `reformat_timestamp` accepts exactly `YYYY-MM-DDTHH:MM:SSZ` inputs with valid
   calendar dates, without fractional/leap seconds. `local_naive` adds a fixed
   offset in minutes and emits `YYYY-MM-DDTHH:MM:SS` without a timezone.
   `unix_ms_string` emits signed base-10 UTC milliseconds since the Unix epoch.
   There is no host timezone, wall clock, or daylight-saving dependency.
   `truncate_timestamp` uses the same input grammar and `precision: day` resets
   UTC time-of-day to `00:00:00Z`. `shift_timestamp` adds an integer number of
   seconds and retains the UTC RFC 3339 representation. Unrepresentable dates
   are errors. TIME-004 examples use a one-minute update delay; the seeded
   generator uses 30..89 seconds. A minus-two-minute skew violates ordering
   for both workloads.
8. Validate original and mutated bodies against the same frozen response
   **permissive** schema. An invalid body aborts the run as an injector/configuration
   error, not a detected semantic fault. Run strict validation as an independent
   baseline result; its expected rejection must not suppress the scenario.
   Record exposure and actual changes; sparse plans may produce no changes and
   must be classified as unexposed rather than detector failures.
   Preserve HTTP status and JSON content type.

The expanded grammar adds `affine` (factor and offset), half-up decimal `round`,
`clip` (inclusive ordered bounds), and `sampled_set`. The latter hashes
`semdrift-sample-v1|salt|original-key-value`, takes the leading 52 SHA-256 bits
as a uniform variate, and writes only when it is below `probability`. A string
key is required. Sparse scenarios may have zero exposure at small N; the
Phase 3 evaluator records this rather than forcing exposure, aborting, or
counting an unexposed attempt as a detector false negative. It separately
reports planned-run detection over every attempted scenario.
Timestamp truncation supports day/hour/minute; reformatting also supports a
date-only string and relabeling an unchanged wall time with a fixed offset.

`evaluation` metadata is evaluator-only: mechanism family, clear/subtle/bound
stratum, strict-schema acceptance, and the bound's assumptions. Compact fixtures
reference literal templates plus independently authored expected field values;
they expand to full baseline/candidate examples before conformance checks.
They never calculate expected values by invoking the injector.

The examples use fully synthetic data. Shared infrastructure, production
traffic, credentials, and internal company code must not enter this project.

### Labels and identifiability

`oracle` is ground truth supplied to the evaluator, never to the detector.
`expected_severity` describes impact in this synthetic domain, not a prescribed
detector score. `consumer_expectation` is explanatory text, not executable code.
Independent, explicit oracle assertions are required for executable benchmark
runs; the reference fixture checks establish only the included examples.

`required_evidence` distinguishes marginal, conditional, joint, and external
consumer-context evidence. ENUM-001 has equal numbers of `APPROVED`/`DECLINED`,
with unchanged risk scores: illustrative 0.3/0.7 values correlate with
approval/decline, while the live generator uses variable low/high clusters.
Swapping only status preserves **both marginal distributions** but changes
the joint relationship. The initial engine learns numeric conditional
distributions `risk_score | status`, choosing sibling field pairs by baseline
eta-squared and minimum support. Fitted-bin `status | risk_score` profiling is
an alternative for a future ablation, not currently implemented.

Bin boundaries, field-pair selection, thresholds, minimum sample counts, and
smoothing are fitted/calibrated without candidate labels. Use support-aware
comparisons, handle sparse/unseen bins explicitly, and correct for testing
many field pairs. Distinguish changed risk mixture from changed conditional
behavior. A marginal-only ablation should miss the balanced swap; a conditional
mode can identify it given sufficient data. Two fixture pairs demonstrate the
relationship, not statistical power or measured detection performance.

**Observability bound:** if a balanced enum is independent of every observed
field, and its permutation preserves the full observable joint distribution,
no black-box statistical detector can distinguish the runs from unpaired
payload populations. Detection then requires an additional observable:
correlated context, paired input/output identity, an invariant, or a semantic
oracle. Do not silently provide such evidence to only one detector or leak
fault metadata into profiling. The bound assumes no paired identities or
sequence/context signal; it is not a claim that every balanced swap is invisible.

Likewise, a distribution change is not automatically a bug. The distribution
scenarios assume a fixed paired workload and unchanged intended model behavior.
A few illustrative payloads cannot establish statistical significance.

## Initial twelve reference scenarios

| ID | Primary category | Change | Evidence needed |
|---|---|---|---|
| SD-UNIT-001 | Unit/scale | All order monetary values: cents to dollars | Marginals/unit context |
| SD-UNIT-002 | Unit/scale | Gateway latency: milliseconds to seconds | Marginals/unit context |
| SD-TIME-001 | Temporal/format | UTC timestamp to offset-less UTC+02 wall time | Format/time context |
| SD-TIME-002 | Temporal/format | ISO timestamp to epoch-millisecond string | Format |
| SD-TIME-003 | Temporal/format | Valid UTC instant truncated to midnight | Time-of-day distribution |
| SD-TIME-004 | Temporal/format | Valid updated_at shifted before created_at | Lifecycle ordering |
| SD-DIST-001 | Distribution/range | Risk score shifted upward by 0.2 | Paired population |
| SD-DIST-002 | Distribution/range | Risk scores collapse to 0.5 | Variance/distribution |
| SD-ENUM-001 | Enum/nullability | Balanced APPROVED/DECLINED swap, risk unchanged | Conditional status given risk |
| SD-ENUM-002 | Enum/nullability | Null coupon code becomes "UNKNOWN" | Null/category rates |
| SD-INV-001 | Cross-field invariant | Order total omits tax | total = subtotal + tax |
| SD-INV-002 | Cross-field invariant | Prediction interval bounds swapped | lower <= prediction <= upper |

UNIT-001 changes all monetary components together, deliberately preserving the
arithmetic invariant. DIST-001 fixtures remain in [0,1]; generated workloads
must constrain the original score to [0,0.8] or this would become structural
drift. ENUM-001 keeps both values inside the existing enum.

## Implemented fifty-case corpus

The original twelve remain in their files; `benchmark/faults/expanded.yaml`
adds thirty-eight. This version deliberately stays within the reference
financial/risk/time domain, rather than inventing unrelated weight, geometry
or storage fields merely to increase the scenario count.

| Category | Clear | Subtle | Bound | Strict-invalid scenarios |
|---|---:|---:|---:|---:|
| Unit/scale | 8 | 2 | 0 | 1 |
| Temporal/format | 7 | 3 | 0 | 3 |
| Distribution/range | 5 | 5 | 0 | 1 |
| Enum/nullability | 6 | 2 | 2 | 1 |
| Cross-field invariant | 8 | 2 | 0 | 1 |

Every category contains ten scenarios. The fifty cases span **24 declared
mechanism families**, not fifty independent mechanisms. Subtle cases include
1–2% scaling errors, a 0.01 risk bias, small dispersion changes, quantization,
coherent clock skew and 2–5% sentinel/accounting contamination. Seven scenarios
have strict-invalid changed responses; forty-three pass both schema strata.
The YAML metadata is the canonical per-scenario classification.

ENUM-009/010 permute independent, fair gateway routing/audit buckets. Their
external policy meaning is evaluator-only. The observability bound applies
under the ideal independent-uniform hash-draw population model, with no paired
IDs or external policy map supplied to a detector. A fixed finite SHA lookup
table is not itself a proof of independence; chance alerts remain possible.
Both cases share a family and do not constitute independent discoveries.

Categories identify the primary injected cause, not mutually exclusive
statistical symptoms. Record secondary symptoms later. Variants with the same
root mechanism must share a family identifier and data split; do not inflate
coverage or leak nearly identical faults across tuning/evaluation sets.
TIME-004 also has a cross-field symptom; it is counted once, not again as a
separate timestamp-ordering fault in the invariant category.

## Deterministic service stubs

The gateway obtains an order from Kotlin and sends that exact order to Python
before returning both bodies. The generator supports IDs 1..1000 and a
configurable integer `SEMDRIFT_SEED` (default 20261206). Its versioned SHA-256
input is `semdrift-v1|seed|order_id|field|draw`. The leading 53 hash bits produce
a uniform variate in [0,1), independently keyed for each field/draw, with no
mutable PRNG state. Repetition and concurrency cannot change a payload.

Subtotal averages four draws, then scales/rounds to USD cents; tax uses a
seeded 5..10% rate and integer half-up rounding. Total is their exact sum.
Latency averages three draws into a variable 40..300 ms synthetic range.
Odd IDs are APPROVED with risk in [0.12,0.44]; even IDs are DECLINED with risk
in [0.54,0.78]. Each risk cluster averages three draws and rounds to six decimals.
Creation is sampled within 14 UTC days from 2026-01-01; updates occur 30..89
seconds later. All requested numeric/timestamp fields vary within both halves.
Currency and the no-coupon null remain intentionally constant categorical data.

IDs 1..500 are profile-training traffic and IDs 501..1000 are the benign
candidate; both contain 250 examples from each risk cluster. They sample the
same generator without sharing IDs, not two copies of constant payloads.
A finite benign split can still trigger a statistical false positive; the
generator and detector do not special-case these ranges to suppress findings.

There are no external APIs, wall clocks, databases, unseeded randomness, or
model downloads. Python uses a fixed CPU float64 PyTorch calculation:
`prediction = total * 0.04`, with interval multipliers 0.8 and 1.2, rounded to six
decimal places. It propagates the order risk unchanged.

The gateway propagates `order.latency_ms`; it is a **seeded synthetic value**,
not measured HTTP latency. The live check measures actual proxy, client and
engine timings separately. Services consume wire types without strict semantic constraints so
schema-valid injections are not preemptively blocked by the consumer.
Malformed requests and upstream failures return non-200 errors, never fallback
predictions. Readiness checks cover each service; gateway readiness checks both
dependencies with bounded requests. No service loads oracle metadata.

Phase 3 adds gateway `routing_bucket` (A/B) and `audit_bucket` (X/Y), each
derived from the low bit of the first SHA-256 byte of
`semdrift-v1|seed|order_id|field|0`. They use distinct field keys from each
other and the order generator. Both gateways receive the same seed. The new
schema fields are optional for compatibility with the original fixture files,
but every live Phase 3 quote contains them. Schemas are frozen identically
across baseline and candidate; no earlier Phase 2 profiles are reused.

The engine and offline replay check are documented in
`detector/engine-py/README.md`. The observed default-seed check detected/localized
all twelve faults and raised no benign alerts. The three boundary checks are
correlated observations from one negative workload split, not three independent
FPR trials. Neither zero observed alerts nor Holm correction proves FPR=0.
This split and the initial faults are now development regression data. New
seeds, held-out workloads, and uncertainty intervals are required for publication.

## Inline capture and development verification

`benchmark/compose.capture.yml` adds a proxy to each response boundary and routes
the gateway's order and prediction requests through them. `runtime_plan.py`
validates the catalog and exports only version, target and mutations. Runtime
plans reject evaluator metadata; detector inputs contain only sanitized
response envelopes. Fault IDs and ground truth remain in the verification
controller and its result directory, not in traces, profiles or drift reports.

The capture policy preserves synthetic numerical/time features and known enums,
HMAC-tokenizes other nonempty strings, and drops unrecognized fields, request
URLs and headers. A random key is shared within one experiment for stable
cross-boundary correlations and removed with its private volume. This is
pseudonymization, not a proof of anonymity for arbitrary production traffic.

`benchmark.verify_live` fits on 500 baseline requests and runs one 500-request
benign split plus twelve separate 500-request fault runs. It verifies actual
client responses against independently recomputed downstream behavior, checks
order-response/ML-request equality in captures, and scores only the captured
responses. Target localization is required; propagated findings on downstream
boundaries are recorded separately rather than counted as independent faults.

Per-run measurements include proxy transform/capture costs, three-boundary
engine fit or score time, and alternating-order direct/proxied client latency
pairs. Exclusive proxy instrumentation omits timing-log writes and final socket
delivery; complete paired client deltas include those costs and network noise.
These sequential, single-environment development measurements have no warmup
correction, repeated-seed confidence intervals or production-load claims.
The same isolated capture implementation is reused by `eval/run_benchmark.py`
for all fifty faults and twenty independent-seed benign pairs. The original
`benchmark.verify_live` command remains a twelve-fault regression check.
See `eval/README.md` for sample-prefix dependence, exposure-aware denominators,
run-level confidence intervals and timing interpretation.

## Reproducible evaluation requirements (later phases)

- Freeze the workload, synthetic identifiers, logical clock, model parameters,
  runtime/container versions, and seeded generators. Record code/schema/data
  digests and seeds in a run manifest. Pair baseline/candidate inputs; keep
  profile-training traffic disjoint from evaluation traffic.
- Include independent no-change runs and benign changes such as allowed
  workload shifts or added samples from the same distribution. Identity copies
  are useful smoke controls, but alone are not a credible false-positive study.
- Report scenario/run-level detection and field-level localization separately.
  Estimate precision only on a declared positive/negative mix. Repeat workload
  seeds, provide uncertainty intervals, and distinguish low sample size from
  evidence of no drift.
- Use practical effect sizes, not p-values alone; calibrate thresholds and
  multiple-testing control on a separate development split.
- `oasdiff` compares API specifications, not runtime semantics. Unchanged specs
  should produce no diff by construction. Report this limitation explicitly,
  include schema-changing positive controls, and compare runtime JSON Schema
  validation plus stronger behavioral/statistical baselines.
- Measure capture, profiling, scoring, and total CI wall time separately, with
  cold/warm conditions and hardware stated. Do not equate example checks with
  benchmark results.

No venue dates, locations, acceptance criteria, novelty claims, or publication
eligibility have been verified in this design phase.
