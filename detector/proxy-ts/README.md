# Inline HTTP capture and fault injection

Node 22+ / TypeScript proxy for the three synthetic SemDrift boundaries. The
proxy forwards requests to a fixed upstream, applies one compiled mutation plan
to matching successful JSON responses **before delivering them to the
consumer**, and appends sanitized JSONL responses. The ML proxy also captures
its JSON request body, allowing verification that it consumed the altered order.
Healthchecks, redirects and error responses are forwarded but not profiled.

## Reproduce the twelve-fault live check

From the repository root, with Docker Compose 2.20+ and the Python engine's
environment installed as described in the root README:

```sh
detector/engine-py/.venv/bin/python -m benchmark.verify_live \
  --output-dir artifacts/phase2-live
```

The output directory must be new. This builds images (including unit tests),
creates a fresh Compose project, starts healthchecked services and three inline
proxies, fits profiles on IDs 1..500, checks benign IDs 501..1000, and executes
each of the twelve faults on those candidate IDs in a separate proxy run. It
exports captures, profiles, drift reports, per-request timing CSVs and per-run
JSON results, then removes only its own containers, network and capture volume.
No existing Compose project is reused. Use `--context NAME` to select a local engine
without changing the active Docker context, `--port-base 19080` for another
three-port localhost range, or `--seed INTEGER` for another workload.

This command remains the initial twelve-fault regression check. The full
fifty-fault evaluation reuses the same capture implementation; see
[`../../eval/README.md`](../../eval/README.md).

It asserts the entire live quote against an independent replay
oracle, checks the captured order equals the ML request and the captured
prediction equals the gateway's nested prediction, checks permissive schema
validity, and requires localization at the injected boundary. The enum swap
must specifically trigger a conditional-numeric check. The engine is passed
only response traces, never the oracle, runtime plan, scenario ID or labels.

## Manual Compose operation

```sh
export CAPTURE_RUN_ID="$(python3 -c 'import uuid; print(uuid.uuid4().hex)')"
export RUNTIME_PLAN="$(.venv/bin/python -m benchmark.runtime_plan)"
docker compose -p semdrift-capture \
  -f benchmark/docker-compose.yml -f benchmark/compose.capture.yml \
  up --build --wait --wait-timeout 180
curl --fail http://127.0.0.1:8083/orders/1/quote
```

`capture-init` creates a random HMAC key in the private named volume before any
proxy starts. Port 8083 is the captured path; 8084 is a separate, unproxied
gateway for paired timing controls. Port 8080 reaches the gateway behind the
order/ML proxies but bypasses gateway-response capture; do not use it to collect
complete three-boundary runs.

Select one fault and a **fresh** run ID, then recreate just the proxies:

```sh
export RUNTIME_PLAN="$(.venv/bin/python -m benchmark.runtime_plan --fault SD-UNIT-001)"
export CAPTURE_RUN_ID="$(python3 -c 'import uuid; print(uuid.uuid4().hex)')"
docker compose -p semdrift-capture \
  -f benchmark/docker-compose.yml -f benchmark/compose.capture.yml \
  up -d --no-deps --force-recreate --wait order-proxy ml-proxy gateway-proxy
curl --fail http://127.0.0.1:8083/orders/501/quote
docker compose -p semdrift-capture \
  -f benchmark/docker-compose.yml -f benchmark/compose.capture.yml \
  cp "gateway-proxy:/data/$CAPTURE_RUN_ID" ./captured-run
```

Export captures before `down --volumes`; removing that project volume destroys
its key and internal traces. Reusing an existing run ID fails instead of mixing
runs. Configuration is immutable for a proxy process. Concurrent experiment
runners must use different Compose projects.

## Privacy and transport scope

- Captures use a fixed field allow-list. Request URLs, IDs, query strings,
  headers, cookies, credentials and unknown fields are not written to JSONL.
  Nonpublic string values such as coupon codes become keyed HMAC-SHA256 tokens;
  empty strings and nulls remain distinguishable.
- Known enum values, numeric measurements and recognizable timestamp shapes
  remain intact for analysis. This is **pseudonymization of synthetic benchmark
  traffic, not a general anonymization guarantee**. Exact numbers/timestamps
  may be sensitive in production. Review the allow-list before using real data.
- One random key is shared across boundaries and runs **within an experiment**
  so correlations/categories are comparable. It is not exported with traces.
  Separate fresh volumes have different keys; combining their tokenized
  categories would introduce artificial drift.
- Files are created exclusively with mode 0600, capture directories with 0700,
  and processes run as nonroot. Capture failures produce an explicit 502 rather
  than silently losing successful observations.
- These are bounded, buffered HTTP/1 JSON proxies, not streaming, WebSocket or
  arbitrary-protocol proxies. Bodies are limited to 1 MiB and upstream requests
  to 1.2 seconds. Compressed successful capture bodies are rejected; the proxy
  requests identity encoding. Baseline response bytes are preserved; mutated
  responses get updated lengths and stale validators removed.

## Timing interpretation

`timings.jsonl` separates upstream wait, request buffering, transformation and
capture writes. `proxy_exclusive_ms` excludes upstream wait, the timing-record
write itself and final socket delivery; it is **not** complete user-visible
overhead. Per-request `client-latency.csv` pairs a direct request with the same
ID through all three proxies, alternating pair order. Its signed latency delta
includes the entire chain, timing-log I/O and network noise. Faulted deltas
also include changed application work. Measurements are sequential development
runs, without warmup removal or load testing; do not treat them as production
latency guarantees.

Each result includes measured engine fit/score time separately from trace
decode/validation, proxy activation, traffic collection and run wall time.
The synthetic payload field `latency_ms` is never used as a performance metric.

## Unit tests

```sh
docker build -t semdrift-proxy-test -f detector/proxy-ts/Dockerfile .
# Alternatively, with Node 22+ installed:
cd detector/proxy-ts
npm ci --ignore-scripts
npm test
```

The final image contains runtime code and validation schemas, but no fault
catalog instances or paired fixtures. The runtime plan permits only a single
target and validated mutations; labels, IDs and extra properties are rejected.
