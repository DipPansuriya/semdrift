# Phase 3 provenance and derived analysis

## Recorded execution versus archived results

**The execution Git commit is unknown: no SHA was recorded during Phase 3.**
The first commit archiving these results is `70a1e75ea16a4469ed8f3345736af485c123db90`.
It is an immutable artifact reference, **not** an exact execution-source revision.
Only 55/66 recorded source hashes match that commit.
The original source-hash list, package versions, thresholds, seeds and image IDs
remain in `manifest.json`; hashes do not reconstruct missing source bytes.
The 6 differing files and 5 absent generated metadata files are listed below.
Do not replace an unknown execution revision with the current HEAD or release tag.

Differing archived source files:

- `benchmark/verify_engine.py`
- `benchmark/verify_live.py`
- `detector/engine-py/pyproject.toml`
- `detector/engine-py/src/semdrift/cli.py`
- `detector/engine-py/src/semdrift/io.py`
- `eval/run_benchmark.py`

Absent archived source files:

- `detector/engine-py/src/semdrift_engine.egg-info/SOURCES.txt`
- `detector/engine-py/src/semdrift_engine.egg-info/dependency_links.txt`
- `detector/engine-py/src/semdrift_engine.egg-info/entry_points.txt`
- `detector/engine-py/src/semdrift_engine.egg-info/requires.txt`
- `detector/engine-py/src/semdrift_engine.egg-info/top_level.txt`

## Immutable input checksums (SHA-256)

| File | SHA-256 |
|---|---|
| `metrics.csv` | `a31a9b75bce9403c0d2d2b3c7b8d0f631dfef06fa84bc0d1d2a265ace1ab079e` |
| `fpr.csv` | `3f875a154404c39cddae5c86cb97dc3718bd654d4559ad451ccc5f0b1248d461` |
| `latency-summary.csv` | `deb73a7e383f96c7c7d208d6e31b787685a1760361563968ea2f900961d147e7` |
| `decisions.csv` | `9c2c275db90f06adb83f8236e50dd7acfa567fc800b81ce5df0cd24326977673` |
| `manifest.json` | `2fa6a77d6811a7efc17119f7a2303d719f4a41caa65ea2bc971827409225a7f0` |
| `artifact-sha256.json` | `adcda975ee62194286ddddb4745b8b9f8c327495ee42685eb20f5e96d485e81b` |

`artifact-sha256.json` verifies the original reports, profiles, execution plans,
captures and tables. Its intentionally private `compose.log` may be absent from
a public checkout; no other missing or changed listed artifact is accepted.
The original checksum manifest is not rewritten to add these derived files.

## Reproduce the post-hoc analysis

From a full-history checkout, with the documented engine/test dependencies:

```sh
detector/engine-py/.venv/bin/python -m eval.analyze_phase3
```

Analysis source SHA-256 (`eval/analyze_phase3.py`): `dcab4ca4ef3519e7e56c88fbd926c24071649db8a83ea22acaed87968f41eb56`.
This command validates frozen inputs before deriving outputs. It never fits or
scores the detector, injects faults, starts services, or changes thresholds.

## Definitions and output interpretation

- **denominator:** Exposed fault runs at the stated N and stratum, not requests or boundaries.
- **mutated_paths:** Distinct mutation destination paths in the frozen execution plan; not copy sources, selection keys, or downstream effects.
- **flagged_paths:** Union of all finding paths at the injected service/operation boundary, at any severity.
- **L_boundary:** The injected boundary has at least one finding. Alerts elsewhere neither help nor penalize this metric.
- **L_field:** Strict equality of flagged_paths and mutated_paths at the injected boundary; additional context paths count as extras.
- **L_exact:** L_boundary AND L_field. Because nonempty mutation paths are boundary-qualified, L_field implies L_boundary and these rates coincide.
- **all_path_coverage:** Every mutated path is flagged at the injected boundary; extra diagnostic paths are allowed.
- **any_path_overlap:** At least one mutated path is flagged at the injected boundary.
- **interpretation:** Post-hoc descriptive diagnostics, not a new detector run, causal root-cause proof, or high-only CI-gate evaluation. Strict equality can reject valid relational explanations.

`localization.csv` and `localization-summary.json` contain all-N/stratum rates;
`localization-details.csv` retains the exact target, flagged, missing and extra
path sets for each fault/N. Fractions use exposed faults, and zero denominators
are blank/null, never fabricated zero rates.

`subtle-faults.csv` contains the exact mutation parameters (including probabilities
and affine offsets), changed-target-response counts and saved-check diagnostics.
These diagnostics describe checks, not a counterfactual causal explanation of misses.
`strict-faults.csv` summarizes the seven strict catches at each N;
`strict-constraints.csv` identifies boundary, payload path, validator keyword and
constraint value. Validator schema paths follow jsonschema's error-report convention.
A response can violate multiple constraints; downstream rejected responses are
correlated effects, not additional independent fault trials.

All Phase A files are derived analyses added after the original run. They are
not part of the frozen Phase 3 capture or its original software release.
