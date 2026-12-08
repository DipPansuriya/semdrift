# SemDrift

Polyglot Semantic Contract Drift Benchmark and CI Detector.

**Status: v0.1.0 released.** A seeded Kotlin -> Python/PyTorch ->
TypeScript system, fifty fault specifications, a Python semantic profiler/scorer,
and inline HTTP injection/capture proxies are implemented. The evaluation harness
compares two OpenAPI payload-validation baselines with SemDrift and runs a
twenty-seed benign sweep. Apache-2.0 licensing, citation metadata, an installable
Python distribution and a severity-gated GitHub Action are included.
Source: [DipPansuriya/semdrift](https://github.com/DipPansuriya/semdrift).
[PyPI](https://pypi.org/project/semdrift-contracts/0.1.0/) |
[GitHub release](https://github.com/DipPansuriya/semdrift/releases/tag/v0.1.0) |
[Zenodo DOI: 10.5281/zenodo.24918729](https://doi.org/10.5281/zenodo.24918729)

**Research snapshot:** [`artifact-v1.0`](https://github.com/DipPansuriya/semdrift/releases/tag/artifact-v1.0)
contains the original evidence, exact-localization analysis, five-seed
replication, and revised manuscript. This artifact version is separate from
the unchanged `semdrift-contracts==0.1.0` engine; it does not republish PyPI
or move the original software tag. `CITATION.cff` describes the research
snapshot; the software DOI above continues to identify the original release.
**Cite the research artifact:** [10.5281/zenodo.24962820](https://doi.org/10.5281/zenodo.24962820).
Zenodo archives all 5,125 tagged source/evidence files at commit
`0526ddb00f750e50281e730838da6b08fc91eb27`, including the full synthetic traces.
The release assets provide source/PDF checksums and a release manifest.
DOI-bearing citation and manuscript updates follow the immutable tag; the
attached PDF's source commit is recorded separately in that manifest.

- [Fault model and implemented 50-scenario taxonomy](docs/fault-model.md)
- [Fault catalog schema](benchmark/schema/fault-catalog.schema.json)
- [First ten faults and paired fixtures](benchmark/faults/representative.yaml)
- [Strict-valid temporal faults](benchmark/faults/strict-temporal.yaml)
- [Expanded cases, subtle faults, and observability bounds](benchmark/faults/expanded.yaml)
- [Permissive OpenAPI baseline](eval/baselines/permissive.openapi.yaml)
- [Strict OpenAPI baseline](eval/baselines/strict.openapi.yaml)
- [Python engine, decision policy, limitations, and verification](detector/engine-py/README.md)
- [Live capture proxy, fault injector, privacy policy, and timing methodology](detector/proxy-ts/README.md)
- [Phase 3 evaluation protocol, metrics, and threats to validity](eval/README.md)
- [IEEE conference paper draft](paper/semdrift_paper.tex) and [bibliography](paper/references.bib)
- [Browser Demo Studio and recording kits](demo/README.md)
- [Four-minute browser narration](docs/demo/browser-narration.md)

## Detector quickstart (no Docker required)

The distribution is **`semdrift-contracts`**; the import and command are
**`semdrift`**. The PyPI name `semdrift` belongs to an unrelated project.
Install with `pip install semdrift-contracts` using Python 3.11-3.13
(3.12 recommended). From a checkout, the deterministic quickstart is:

```sh
python3.12 -m venv detector/engine-py/.venv
detector/engine-py/.venv/bin/python -m pip install semdrift-contracts==0.1.0
detector/engine-py/.venv/bin/python examples/make_traces.py --output-dir artifacts/quickstart
detector/engine-py/.venv/bin/semdrift fit artifacts/quickstart/baseline.jsonl \
  --output artifacts/quickstart/profile.json
detector/engine-py/.venv/bin/semdrift score artifacts/quickstart/candidate-clean.jsonl \
  --profile artifacts/quickstart/profile.json --output artifacts/quickstart/report.json \
  --summary artifacts/quickstart/summary.md --fail-on high
```

The clean example exits 0. Replace `candidate-clean.jsonl` with
`candidate-high.jsonl` to exercise a blocking drift (exit 1).
Invalid/inconclusive input exits 2, never a clean pass. The CLI defaults to
blocking medium and high findings; `--fail-on high` matches the Action default.
For an editable source installation, use `pip install -e ./detector/engine-py`.

| Context | Decision policy |
|---|---|
| CLI default (`--fail-on medium`) | Exit 1 for medium or high findings |
| GitHub Action default (`fail-on: high`) | Exit 1 for high findings; medium-only drift remains visible and exits 0 |
| Phase 3 benchmark | Count any drift at any of the three boundaries, regardless of the later CI severity gate |

Benchmark precision/recall/F1 therefore do **not** measure the high-only
Action's blocking performance. Invalid/inconclusive inputs exit 2 under
either CLI/Action gate; benchmark inconclusive runs are explicit nonalerts.

### GitHub Action

This workflow example runs the local Action in a checkout of this repository.
For another repository, use `DipPansuriya/semdrift` pinned to a reviewed
commit. Supply actual baseline/candidate traces from your
integration tests instead of the deterministic examples:

```yaml
name: SemDrift
on: [pull_request]
permissions:
  contents: read
jobs:
  semantic-contract:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@d23441a48e516b6c34aea4fa41551a30e30af803 # v6
      - name: Generate demonstration traces
        run: python3 examples/make_traces.py --output-dir artifacts/quickstart
      - uses: ./
        id: semdrift
        with:
          baseline: artifacts/quickstart/baseline.jsonl
          candidate: artifacts/quickstart/candidate-clean.jsonl
          fail-on: high
```

The Action installs its bundled engine, handles one service/operation boundary,
prints a bounded Markdown report, and writes the GitHub job summary. Outputs
are `report` (JSON path), `summary` (Markdown path), `status`, and `exit-code`.
High-severity findings fail the step; medium-only findings remain visible but
pass with the default gate. It does not automatically post a PR comment or
request a write token. The Markdown is suitable for a separately authorized
comment-publishing step.

### Package verification and citation

```sh
detector/engine-py/.venv/bin/python -m pip install './detector/engine-py[test,release]'
detector/engine-py/.venv/bin/python -m unittest discover -s detector/engine-py/tests -v
detector/engine-py/.venv/bin/python -m build --outdir artifacts/dist detector/engine-py
detector/engine-py/.venv/bin/python -m twine check artifacts/dist/*
```

The quickstart tests execute the comparison shell step from `action.yml`,
including clean, high/medium drift, invalid and inconclusive cases. They are
local integration checks. The
[v0.1.0 release workflow](https://github.com/DipPansuriya/semdrift/actions/runs/47769217267)
also built and tested the distribution on GitHub before publishing to PyPI
through Trusted Publishing. This is not a hosted benchmark or a standalone
invocation of the complete composite Action.
See [LICENSE](LICENSE) (Apache-2.0) and [CITATION.cff](CITATION.cff).
The original version-specific software DOI is
[10.5281/zenodo.24918729](https://doi.org/10.5281/zenodo.24918729).
It predates the localization and five-seed additions; cite the
[`artifact-v1.0` research DOI](https://doi.org/10.5281/zenodo.24962820)
for those results. Both archived tags predate their DOI assignment; citation
and manuscript updates are subsequent commits on `main`, without moving tags.

## Run the three services

Requires a running Docker engine with Compose v2.20+ and Python 3.11+ for the
dependency-free smoke test. No host JDK, Gradle, Node, or PyTorch is needed.
On macOS with Colima, start the Docker engine with `colima start` first.
The first build downloads official base images and package dependencies;
subsequent builds use Docker's cache. Service unit tests run during image builds.

```sh
cd benchmark
docker compose up --build --wait --wait-timeout 180
python3 smoke_test.py
docker compose ps
curl --fail http://127.0.0.1:8080/orders/1/quote
docker compose down
```

`docker compose up --build` also works in the foreground; run the smoke test in
another terminal after the healthchecks pass. Only the gateway is published,
bound to localhost. To avoid a port conflict:

```sh
SEMDRIFT_PORT=18080 docker compose up --build --wait --wait-timeout 180
SEMDRIFT_BASE_URL=http://127.0.0.1:18080 python3 smoke_test.py
```

| Service | API | Behavior |
|---|---|---|
| `order-kotlin` | `GET /orders/{order_id}` | IDs 1..1000; seeded variable amounts, latency, timestamps and low/high risk clusters correlated with approval/decline |
| `ml-python` | `POST /predict` | Consumes the full order; fixed CPU float64 calculation with no downloaded model |
| `gateway-ts` | `GET /orders/{order_id}/quote` | Fetches an order, forwards it to Python, returns both payloads |

Every service has `/health`; gateway readiness checks both dependencies.
Unknown orders return 404, malformed IDs return 400, invalid prediction inputs
return 422, and upstream failures return 502 (503 for readiness). Outbound
requests have a 1.5-second per-request timeout. No success-shaped fallbacks.

All numeric workload fields and timestamps are deterministically generated
from SHA-256 keyed by generator version, seed, order ID, feature, and draw.
The default `SEMDRIFT_SEED` is `20261206`. Repeating an ID/seed returns the same
payload regardless of request order or concurrency. Amounts satisfy
`total = subtotal + tax`; updates follow creation by 30..89 seconds.
`latency_ms` varies per order but remains **synthetic**, not measured latency;
the gateway propagates the order's value. There is no wall clock, unseeded
randomness, external API, or production data.

IDs 1..500 and 501..1000 form an independent-ID benign split from the same
generator, with balanced low/high risk cohorts. This permits testing finite
sample noise instead of comparing zero-variance constants. Change the seed for
a new workload with `SEMDRIFT_SEED=20261207 docker compose up --wait`.

Build-time checks cover Kotlin controller behavior, Python request validation
and deterministic inference, and gateway forwarding/errors/timeouts. The smoke
test covers live readiness, repeated quotes, both risk/status cohorts, and
error responses. To force a fresh run of build-time service tests:

```sh
docker compose build --no-cache
```

## Verify the specification

Python 3.11+:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m unittest discover -s tests -v
```

These checks validate the specification, fixture payloads, conditional enum
relationship, and permissive/strict schema acceptance matrix. They do not
measure detector accuracy; use the smoke test above to exercise HTTP services.
The explicit `rfc3339-validator` dependency enables JSON Schema date-time
assertions; without it, the validator can silently skip that format check.

## Verify the initial engine

With the stack running, execute from the repository root:

```sh
python3.12 -m venv detector/engine-py/.venv
detector/engine-py/.venv/bin/python -m pip install -e detector/engine-py -r requirements-dev.txt
detector/engine-py/.venv/bin/python -m unittest discover -s detector/engine-py/tests -v
detector/engine-py/.venv/bin/python -m benchmark.verify_engine \
  --base-url http://127.0.0.1:8080 --seed 20261206 --output-dir artifacts/phase2-smoke
```

Observed development check: **12/12 offline faults detected and localized; zero
benign alerts across three response boundaries** for the 500/500 split with
seed 20261206. Detailed JSON reports and traces are written to the output
directory. This is not a population-FPR estimate or a held-out paper benchmark.
See the engine README for the conservative KS calibration and coverage limits.

## Verify the live pipeline

After installing the engine environment above, run from the repository root.
The harness owns a fresh Compose project; a separate running stack is not needed:

```sh
detector/engine-py/.venv/bin/python -m benchmark.verify_live \
  --output-dir artifacts/phase2-live
```

It builds and healthchecks the stack, captures 500 baseline requests, checks
500 benign candidates and each of the twelve live faults, exports sanitized
traces/reports/timings, and removes only its own containers and capture volume.
The output directory must be new. Optional `--context NAME` selects a Docker
engine without changing the active context; `--port-base 19080` changes its
three localhost ports. Details and manual Compose commands are in the proxy README.

Capture uses a default-deny field allow-list and experiment-scoped HMAC tokens.
Synthetic numbers/timestamps and known enums remain visible for analysis:
this is pseudonymization, not a general guarantee of anonymity for real traffic.
Timing reports distinguish exclusive proxy costs from complete paired
direct/proxied client latency and measured engine fit/score time.

Earlier Phase 2 live development check (before the new bucket fields;
seed 20261206, 500 responses per boundary/run):
**12/12 faults detected and localized; zero benign alerts on the 500/500 split**.
The balanced enum swap triggered conditional checks. All live payloads passed
permissive validation; only TIME-001/002 failed strict validation.
On the no-fault candidate run, paired three-proxy client overhead was
**1.83 ms p50 / 5.17 ms p95**. Fitting all three profiles took 56.5 ms; scoring
all three boundaries took 31.2–40.2 ms per candidate run. These are local,
sequential development measurements, not population-FPR or production-latency
claims. Full results: `artifacts/phase2-live-final/summary.json`.

## Run the full benchmark

```sh
detector/engine-py/.venv/bin/python -m eval.run_benchmark \
  --output-dir eval/results/reproduction-1
```

The fifty scenarios include 34 clear, 14 subtle and two explicitly labeled
observability-bound faults across 24 mechanism families. Every candidate passes
permissive validation; seven scenarios produce strict-invalid changed payloads.
The harness executes all fifty live faults and twenty independent-seed benign
pairs, evaluating nested prefixes N=50, 100, 500. It exports CSV/JSON confusion
metrics, exposure counts, Wilson FPR intervals and paired end-to-end overhead.
See the evaluation README before interpreting the tables: zero alerts on
twenty benign seeds still has a 95% Wilson upper bound of about 16.11%.

### Recorded Phase 3 development results

The completed run is in `eval/results/phase3-v1/`: 91 live captures, 630
detector/run/sample-size decisions, all fifty scenarios exposed at every N,
and recorded source/artifact checksums. No detector thresholds were retuned.
[Provenance and pinned CSV hashes](eval/results/phase3-v1/PROVENANCE.md)
identify the commit that first archived the results, not an execution revision:
the execution SHA was not recorded, and that commit matches only 55/66 recorded
source hashes.

| Detector | N | Precision | Recall | F1 |
|---|---:|---:|---:|---:|
| Permissive OpenAPI | 50/100/500 | undefined | 0.000 | 0.000 |
| Strict OpenAPI | 50/100/500 | 1.000 | 0.140 | 0.246 |
| SemDrift | 50 | 1.000 | 0.540 | 0.701 |
| SemDrift | 100 | 1.000 | 0.620 | 0.765 |
| SemDrift | 500 | 1.000 | 0.660 | 0.795 |

At N=500, SemDrift detected 33/50 faults: 32/34 clear, 1/14 subtle
and 0/2 observability-bound cases. Each detection alerted at the injected
boundary and covered every mutated path. Strict equality between the flagged
and mutated path sets holds for **19/50** faults; relational findings can also
flag unchanged contextual fields. The original `target_localized` column
measures any target-path overlap, not exact localization. The post-hoc
[localization tables](eval/results/phase3-v1/localization.csv) separate these
definitions. Observable-only recall was 33/48 (68.75%).
Misses include small/sparse changes, hour/minute truncation, cross-level
latency equality and a strictly positive update-delay constraint. Strict
validation caught rare out-of-range risk contamination that SemDrift missed:
statistical detection supplements rather than replaces schema validation.

All three detectors observed 0/20 benign alerts at each N; the pointwise
95% Wilson interval is **0–16.11%**. Sample sizes are nested prefixes, not
independent experiments. At N=500, the median across twenty benign runs was
**1.72 ms** for the paired client-overhead p50 and **3.26 ms** for its p95;
median three-boundary engine scoring was **38.15 ms**. These are medians of
run-level statistics on a shared host, not pooled quantiles or production
guarantees. Full per-category/all-N tables are in `metrics.csv`, with FPR and
latency tables in the same results directory.

### Positive-workload replication

The [replication protocol](eval/README.md#five-seed-positive-replication)
adds four predeclared positive seeds at N=500, retaining the original
seed as the fifth run. Each new seed receives fresh live captures for all
fifty faults. Scoring-core, configuration, catalog, and service/proxy hashes
are checked against the frozen evidence.
Per-seed metrics use the **same twenty original benign controls**, not
one hundred new negatives. The runner exports mean, sample standard
deviation, min/max, stratum results, and per-fault localization stability.

The [completed five-seed results](eval/results/phase3-multiseed/multiseed-summary.csv)
give **recall 0.660 ± 0.000** and **F1 0.795 ± 0.000** (sample SD);
observed ranges are 0.660–0.660 and 0.795–0.795. Every seed detects the
same 33 faults: 32/34 clear, 1/14 subtle, and 0/2 observability-bound.
Boundary hits/full-path coverage remain 33/50 and exact field-set equality
19/50. Baseline numerical/time populations differ across seeds; unchanged
binary decisions do not imply zero uncertainty or production generalization.

```sh
detector/engine-py/.venv/bin/python -m eval.run_multiseed \
  --output-dir eval/results/reproduction-multiseed-1
```

## Build the paper draft

The IEEEtran two-column draft uses the recorded Phase 3 tables and the Phase 2/4
verification disclosures. With Tectonic installed, run from the repository root:

```sh
mkdir -p artifacts/paper
(cd paper && tectonic --keep-logs --keep-intermediates \
  --outdir ../artifacts/paper semdrift_paper.tex)
```

The locally verified PDF is `artifacts/paper/semdrift_paper.pdf`: five pages
including fourteen references. Table rows are checked against the recorded CSVs.
The draft explicitly distinguishes benchmark any-drift decisions from the
Action's later high-severity gate. It links the published package and software
archive, while distinguishing hosted packaging checks from the local benchmark.
For a review PDF, change `\anonymousfalse` to `\anonymoustrue` at the top
of `paper/semdrift_paper.tex`. This hides the author, identifying
repository/package links, DOI, archival commit, citation metadata references,
and identifying AI-log details while retaining a generic AI-assistance
disclosure. It does **not** sanitize a separately submitted source archive,
Git history, raw logs, or their identifying provenance.
As checked on December 7, 2026, the [official ASE 2027 homepage](https://conf.researchr.org/home/ase-2027)
confirms October 24-28, 2027 in El Paso and lists only Research Papers.
The intended Tools & Datasets track's CFP, page limit/template, submission
deadlines, anonymity, video, and artifact requirements remain unverified.
The Research Track and dates pages returned a CAPTCHA during this check;
do not apply another track's rules to this draft or treat the current
five-page IEEE format as confirmed submission compliance.

Kind, held-out production evaluation, and peer-reviewed publication remain
deferred. The Zenodo DOI identifies the software release, not an accepted paper.

Base image tags and direct dependency versions are pinned; Node has a lockfile.
Full transitive locks and image digests are still required for the release
benchmark. This stub is not yet a bit-for-bit reproducible release artifact.
