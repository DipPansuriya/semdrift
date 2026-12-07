# SemDrift demo recording kits

## Browser Demo Studio (recommended)

From the repository root, install the released engine and the schema validators.
Skip environment creation if you already have this virtual environment:

```sh
python3.12 -m venv detector/engine-py/.venv
detector/engine-py/.venv/bin/python -m pip install 'semdrift-contracts[test]==0.1.0'
detector/engine-py/.venv/bin/python -m demo.web_demo
# Or: add --anonymous for redacted responses and artifact links.
```

Open **http://127.0.0.1:8765**. Five keyboard-navigable views show the architecture,
three genuine engine comparisons, actual CLI-generated Markdown, CSV-backed
benchmark results, and reproducibility instructions. The optional live ping
does not replace the saved captures used for scoring.

See [browser narration and recording instructions](../docs/demo/browser-narration.md).
The server binds only to loopback, accepts fixed scenario IDs rather than input
paths or arbitrary commands, and uses the installed `semdrift-contracts==0.1.0`.
No frontend dependencies or build step are needed. `--port` and `--output-dir`
are optional; output directories must be new. Anonymous mode redacts known
identity fields, not every possible identifying fingerprint of a public project.

## Terminal recording kit (alternative)

**What this produces:** a real, reproducible terminal walkthrough and a spoken
script. You record the screen and your voice; this kit does not generate an MP4.
Target length: approximately **4:20**, including pauses. Rehearse once and adjust
your pace to stay between three and five minutes.

The terminal runs the installed engine against saved, pseudonymized HTTP captures
from `eval/results/phase3-v1/`. It does **not** start services, inject new live
faults, rerun the full benchmark, or demonstrate a hosted GitHub Action.
Say this explicitly. The short recording trades live infrastructure setup for a
repeatable demonstration of the actual detector and schema validators.

## Prepare before recording

From the repository root, use the existing engine environment:

```sh
detector/engine-py/.venv/bin/python -m demo.run_demo \
  --output-dir artifacts/demo-rehearsal --no-pause
```

For a fresh checkout, first create an environment and install the released engine
with its schema-validation dependencies:

```sh
python3.12 -m venv detector/engine-py/.venv
detector/engine-py/.venv/bin/python -m pip install 'semdrift-contracts[test]==0.1.0'
```

No Docker, network access, new dependencies, or downloads are needed during the
recording after setup. Run the rehearsal after installation. Expected outcomes:
both schemas accept 500/500 faulted order responses; the clean CLI exits 0; the
faulted CLI exits 1. The runner itself exits 0 only after its expected decisions
are verified. Any unexpected decision/error aborts the demonstration.

Each invocation requires a **new output directory**. Use a new name for each
take instead of deleting evidence or overwriting reports.

## Record

1. Use a dedicated terminal window with a neutral background, approximately
   100 columns, and a readable 20-24 pt font. Test that scene 6 fits vertically.
   Close unrelated tabs and enable Do Not Disturb. Do not expose work systems,
   credentials, notifications, or private browser tabs.
2. On macOS, press **Shift-Command-5**, choose a screen region containing only the
   terminal, and select your microphone under Options. Make a short audio test.
   Use 1080p-sized framing where practical; prioritize legibility over a tiny font.
3. Keep the narration below on a second screen or printed notes outside the
   captured region. There is no need to type long commands on camera.
4. Start this command, begin recording at the first prompt, and press Enter:

   ```sh
   detector/engine-py/.venv/bin/python -m demo.run_demo \
     --output-dir artifacts/demo-take-1
   ```

5. Each Enter advances to a clean terminal scene. Narrate while that scene is
   visible. The clean and fault scenes execute actual CLI commands; allow their
   output to finish before explaining the outcome.
6. Hold the final screen for several seconds, then stop recording. Trim the
   setup/stop footage and listen to the entire result before publishing.

The native recorder may save MOV. Check the eventual venue's format, duration,
accessibility, anonymity, and hosting rules; export H.264 MP4 using a video editor
if needed rather than simply renaming the extension. Add captions if possible.
Do not upload an identifying public demo as an anonymous review artifact.

## Timed narration

The six terminal scenes match these six segments. The timestamps are targets,
not an automated playback schedule.

### 0:00-0:35 — Scene 1: the problem and architecture

> I'm Dip Pansuriya, and this is SemDrift: a semantic contract drift detector and
> a polyglot benchmark. An API can return two hundred OK and perfectly valid JSON
> while silently changing what its values mean. Our testbed connects Kotlin,
> Python with PyTorch, and TypeScript. Proxies capture service-boundary traffic,
> and the engine compares a candidate against a learned baseline. This recording
> re-scores saved HTTP captures; it is not a new live fault-injection run.

Point briefly to the service chain and the explicit replay label.

### 0:35-1:10 — Scene 2: schema-valid, meaning-invalid

> Here is the monetary-scale fault. The producer changes cents to dollars,
> but the consumer still interprets the values as cents. Baseline subtotals are
> in the thousands; this recorded candidate has a subtotal of thirty-one point
> seven six. The fields remain numbers, and total still equals subtotal plus
> tax. Both our permissive and strict schemas accept all five hundred candidate
> orders, because neither schema encodes the consumer's unit assumption.

Point to the JSON and the two real acceptance counts. Do not describe the first
baseline and candidate records as a paired before/after example.

### 1:10-1:45 — Scene 3: benign traffic passes

> First, let's check a benign comparison. These are separate order populations
> generated with the same seed and no injected fault. The first command fits
> the profile from baseline traffic only. The second scores the candidate using
> the high-severity gate. It returns no drift and exit code zero. This confirms
> the expected result for this example, not that every legitimate workload will
> always pass.

Let both commands finish. Point to `NO_DRIFT`, `PASS`, and exit code 0.

### 1:45-2:30 — Scene 4: semantic drift blocks the gate

> Now we replay the faulted orders against the fault experiment's own baseline.
> This is a different baseline from the benign seed, so we are not mixing
> experiments. The same scoring command now reports drift, identifies the
> affected monetary fields, and returns exit code one. That is a real detector
> result, not a simulated failure. The detailed JSON report retains the checks
> and statistical evidence. Our recording helper continues only because this
> failure is expected; an unexpected result would stop the demo.

Point to actual high-severity findings and exit code 1. Do not equate every
finding with a separate fault or claim unsupported causal inference.

### 2:30-3:05 — Scene 5: CI integration

> The repository's composite GitHub Action uses the same fit-and-score flow.
> You provide baseline and candidate traces from integration tests, then choose
> the failure threshold. High-severity findings block by default; medium findings
> remain visible. Invalid or inconclusive inputs also fail rather than silently
> passing. The Action produces JSON evidence and a Markdown job summary. This
> recording demonstrates local CLI behavior, not a hosted Action execution or
> an automatically posted pull-request comment.

The printed Action description is a walkthrough, not an execution of
`action.yml`. For integration details, link viewers to the root README.

### 3:05-4:20 — Scene 6: evidence, limits, and adoption

> Here are the recorded benchmark results at five hundred samples. SemDrift's F1
> is point seven nine five, compared with point two four six for strict validation.
> It detects thirty-two of thirty-four clear faults, but only one of fourteen
> subtle faults. That sensitivity gap is an open challenge, not something we
> removed from the benchmark.
>
> There were zero alerts in twenty benign seed pairs, but the confidence interval
> still extends to sixteen point one one percent. The recorded proxy-chain
> overhead was measured on a shared local host, not production. These benchmark
> scores count any drift, unlike the high-only gate we just demonstrated.
> Capture is pseudonymization, not universal anonymity.
>
> SemDrift complements explicit contracts rather than replacing them. Install
> semdrift-contracts, try the quickstart, or reproduce the fifty-fault benchmark
> from the public repository. The software release has a Zenodo DOI for citation.

All displayed benchmark numbers are read directly from the recorded CSVs.
The installed engine is re-run only for the two demonstration comparisons.

## Final checks and publishing text

- The video is 3-5 minutes and speech is audible without clipping.
- Schema acceptance and the clean/fault exit codes are visible at readable size.
- The replay and local-execution qualifications remain in the final edit.
- No benchmark thresholds, labels, or result files were edited for the recording.
- Author identity and public links are appropriate for the eventual venue.
- Captions spell the package **semdrift-contracts**, not the unrelated
  `semdrift` PyPI package.

Suggested public title:
**SemDrift: Catching Schema-Valid Semantic Drift in CI**

Suggested description:

> A short walkthrough of SemDrift's schema validation and semantic CI gate,
> replaying saved HTTP captures from its Kotlin/Python/TypeScript benchmark.
> Shows a benign comparison, a monetary-scale fault, and recorded results with
> limitations. This is a local detector replay, not a fresh live benchmark or
> hosted GitHub Action run.
>
> Source: https://github.com/DipPansuriya/semdrift
>
> Package: https://pypi.org/project/semdrift-contracts/0.1.0/
>
> Software DOI: https://doi.org/10.5281/zenodo.24918729
