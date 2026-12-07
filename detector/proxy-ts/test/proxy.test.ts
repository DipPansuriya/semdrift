import assert from "node:assert/strict";
import { once } from "node:events";
import { mkdtemp, readFile, readdir, rm } from "node:fs/promises";
import { readFileSync } from "node:fs";
import { createServer, request as httpRequest, type Server } from "node:http";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import test, { type TestContext } from "node:test";
import { parse as parseYaml } from "yaml";
import { isObject, parseJson } from "../src/json";
import { mutate, parsePlan, type Plan } from "../src/plan";
import { sanitize } from "../src/privacy";
import { createProxy } from "../src/server";
import { JsonlSink, type Channel, type Sink } from "../src/sink";

const key = Buffer.alloc(32, 7); // Test-only key; runtime keys are randomly generated outside the image.
const baseline = parsePlan('{"version":"0.1","target":null,"mutations":[]}');
const order = {
  subtotal: 2500, tax: 200, total: 2700, currency: "USD",
  created_at: "2026-01-15T12:00:00Z", updated_at: "2026-01-15T12:01:00Z",
  latency_ms: 173.125, risk_score: 0.3, status: "APPROVED", coupon_code: "private-coupon",
};
const root = resolve(__dirname, "../../../..");

class MemorySink implements Sink {
  records: Record<Channel, object[]> = { requests: [], responses: [], timings: [] };
  async write(channel: Channel, record: object) { this.records[channel].push(record); }
  async close() {}
}

async function listen(t: TestContext, server: Server): Promise<string> {
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  t.after(async () => {
    server.closeAllConnections();
    await new Promise<void>((resolve, reject) => server.close(error => error ? reject(error) : resolve()));
  });
  const address = server.address();
  assert(address && typeof address !== "string");
  return `http://127.0.0.1:${address.port}`;
}

test("runtime plans reject labels, multiple faults, invalid operators, conflicting writes, and duplicate JSON", () => {
  for (const value of [
    { ...baseline, oracle: { label: "semantic_drift" } },
    { ...baseline, id: "SD-UNIT-001" },
    { ...baseline, faults: [] },
    { version: "0.1", target: null, mutations: [{ op: "set", path: "/total", value: 1 }] },
    { version: "0.1", target: { service: "order-kotlin", operation_id: "getOrder", response_status: 200 }, mutations: [] },
  ]) {
    assert.throws(() => parsePlan(JSON.stringify(value)));
  }
  const plan: Plan = {
    version: "0.1", target: { service: "order-kotlin", operation_id: "getOrder", response_status: 200 },
    mutations: [{ op: "set", path: "/total", value: 1 }, { op: "set", path: "/total", value: 2 }],
  };
  assert.throws(() => parsePlan(JSON.stringify(plan)), /conflicting/);
  for (const text of ['{"a":1,"a":2}', '{"a":NaN}', '{"a":1e999}', '{"a":9007199254740993}', '{"a":1,}']) {
    assert.throws(() => parseJson(text));
  }
});

test("all fifty YAML scenarios execute identically to their independent paired fixtures", () => {
  let count = 0;
  for (const file of ["representative.yaml", "strict-temporal.yaml", "expanded.yaml"]) {
    const catalog: unknown = parseYaml(readFileSync(join(root, "benchmark/faults", file), "utf8"));
    assert(isObject(catalog) && Array.isArray(catalog.faults));
    for (const fault of catalog.faults) {
      assert(isObject(fault) && Array.isArray(fault.fixtures));
      const plan = parsePlan(JSON.stringify({ version: "0.1", target: fault.target, mutations: fault.mutations }));
      for (const fixture of fault.fixtures) {
        assert(isObject(fixture));
        if (typeof fixture.base === "string") {
          assert(isObject(catalog.fixture_templates) && isObject(fixture.expected));
          const base: unknown = catalog.fixture_templates[fixture.base];
          assert(isObject(base));
          assert.deepEqual(mutate(base, plan.mutations), { ...base, ...fixture.expected });
        } else {
          assert(isObject(fixture.baseline));
          assert.deepEqual(mutate(fixture.baseline, plan.mutations), fixture.candidate);
        }
      }
      count++;
    }
  }
  assert.equal(count, 50);
});

test("sparse selection is deterministic, includes unchanged records and rejects invalid keys", () => {
  const operations = [{ op: "sampled_set" as const, path: "/coupon_code", value: "UNKNOWN",
    key: "/created_at", probability: 0.02, salt: 34 }];
  const selected = { ...order, created_at: "2026-01-15T12:34:56Z", coupon_code: null };
  assert.equal(mutate(selected, operations).coupon_code, "UNKNOWN");
  assert.deepEqual(mutate(selected, operations), mutate(selected, operations));
  const unselected = { ...selected, created_at: "2026-01-15T12:34:57Z" };
  assert.equal(mutate(unselected, operations).coupon_code, null);
  assert.throws(() => mutate({ ...selected, created_at: 123 }, operations));
});

test("mutations use original operands, decimal arithmetic and strict dates without changing input", () => {
  const original = { a: 0.1, b: 0.2 };
  assert.deepEqual(mutate(original, [{ op: "offset", path: "/a", value: 0.2 }]), { a: 0.3, b: 0.2 });
  assert.deepEqual(mutate(original, [
    { op: "copy", path: "/a", from: "/b" }, { op: "copy", path: "/b", from: "/a" },
  ]), { a: 0.2, b: 0.1 });
  assert.deepEqual(original, { a: 0.1, b: 0.2 });
  assert.throws(() => mutate({ a: true }, [{ op: "scale", path: "/a", factor: 2 }]));
  assert.throws(() => mutate({ a: "2026-02-30T12:00:00Z" }, [{ op: "truncate_timestamp", path: "/a", precision: "day" }]));
  assert.throws(() => mutate({}, [{ op: "set", path: "/missing", value: 1 }]));
});

test("privacy is default-deny with stable keyed tokens and retained analytic features", () => {
  const value = { ...order, secret: "password", email: "private@example.test", order_id: 123 };
  const sanitized = sanitize("order-kotlin", value, key);
  const serialized = JSON.stringify(sanitized);
  for (const secret of ["password", "private@example.test", "private-coupon", "order_id", "secret"]) {
    assert(!serialized.includes(secret));
  }
  assert.equal(sanitized.total, order.total);
  assert.equal(sanitized.created_at, order.created_at);
  assert.equal(sanitized.status, "APPROVED");
  assert.equal(sanitized.coupon_code, sanitize("order-kotlin", value, key).coupon_code);
  assert.notEqual(sanitized.coupon_code, sanitize("order-kotlin", value, Buffer.alloc(32, 8)).coupon_code);
  assert.equal(sanitize("order-kotlin", { coupon_code: null }, key).coupon_code, null);
  assert.equal(sanitize("order-kotlin", { coupon_code: "" }, key).coupon_code, "");
  const suspect = sanitize("order-kotlin", { created_at: "email@example.test" }, key);
  assert(!JSON.stringify(suspect).includes("email@example.test"));
});

test("malformed request targets return an error without terminating the proxy", async t => {
  const upstream = await listen(t, createServer((_req, res) => {
    res.writeHead(200, { "content-type": "application/json" });
    res.end('{"status":"ok"}');
  }));
  const sink = new MemorySink();
  const proxy = await listen(t, createProxy({
    upstream, service: "order-kotlin", plan: baseline, privacyKey: key, sink, timeoutMs: 500, maxBodyBytes: 10000,
  }));
  const status = await new Promise<number>((resolve, reject) => {
    const request = httpRequest(proxy, { path: "//[" }, response => {
      response.resume();
      resolve(response.statusCode ?? 0);
    });
    request.on("error", reject);
    request.end();
  });
  assert.equal(status, 400);
  assert.equal((await fetch(`${proxy}/health`)).status, 200);
  assert.equal(sink.records.responses.length, 0);
});

test("baseline HTTP is transparent while traces exclude headers, URLs, credentials and raw coupons", async t => {
  const raw = JSON.stringify(order, null, 2);
  const upstream = await listen(t, createServer((req, res) => {
    assert.equal(req.headers.authorization, "Bearer private-token");
    res.writeHead(200, {
      "content-type": "application/json", "etag": '"unchanged"',
      "set-cookie": "private-cookie", "connection": "close, x-hop", "x-hop": "discard",
    });
    res.end(raw);
  }));
  const sink = new MemorySink();
  const proxy = await listen(t, createProxy({
    upstream, service: "order-kotlin", plan: baseline, privacyKey: key, sink, timeoutMs: 500, maxBodyBytes: 10000,
  }));
  const response = await fetch(`${proxy}/orders/123?secret=query-value`, { headers: { authorization: "Bearer private-token" } });
  assert.equal(response.status, 200);
  assert.equal(await response.text(), raw);
  assert.equal(response.headers.get("etag"), '"unchanged"');
  assert.equal(response.headers.get("x-hop"), null);
  assert.equal(sink.records.responses.length, 1);
  assert.equal(sink.records.timings.length, 1);
  const trace = JSON.stringify(sink.records);
  for (const secret of ["private-token", "private-cookie", "query-value", "/orders/123", "private-coupon"]) assert(!trace.includes(secret));
});

test("live mutation precedes downstream consumption and removes stale response validators", async t => {
  const upstream = await listen(t, createServer((_req, res) => {
    res.writeHead(200, { "content-type": "application/json", "etag": '"old"', "content-md5": "old-digest" });
    res.end(JSON.stringify(order));
  }));
  const sink = new MemorySink();
  const plan = parsePlan(JSON.stringify({
    version: "0.1", target: { service: "order-kotlin", operation_id: "getOrder", response_status: 200 },
    mutations: [
      { op: "scale", path: "/subtotal", factor: 0.01 },
      { op: "scale", path: "/tax", factor: 0.01 },
      { op: "scale", path: "/total", factor: 0.01 },
    ],
  }));
  const proxy = await listen(t, createProxy({ upstream, service: "order-kotlin", plan, privacyKey: key, sink, timeoutMs: 500, maxBodyBytes: 10000 }));
  const response = await fetch(`${proxy}/orders/1`);
  assert.equal(response.status, 200);
  const body: unknown = await response.json();
  assert(isObject(body));
  assert.equal(body.total, 27);
  assert.equal(body.coupon_code, "private-coupon");
  assert.equal(response.headers.get("etag"), null);
  assert.equal(response.headers.get("content-md5"), null);
  assert(isObject(sink.records.responses[0]));
  assert(isObject(sink.records.timings[0]) && sink.records.timings[0].mutated === true);
});

test("POST payloads are forwarded unchanged and captured separately with sanitization", async t => {
  const raw = JSON.stringify(order);
  const upstream = await listen(t, createServer(async (req, res) => {
    const chunks: Buffer[] = [];
    for await (const chunk of req) chunks.push(Buffer.from(chunk));
    assert.equal(Buffer.concat(chunks).toString(), raw);
    res.writeHead(200, { "content-type": "application/json" });
    res.end(JSON.stringify({ risk_score: 0.3, prediction: 108, lower_bound: 86.4, upper_bound: 129.6 }));
  }));
  const sink = new MemorySink();
  const proxy = await listen(t, createProxy({
    upstream, service: "ml-python", plan: baseline, privacyKey: key, sink, timeoutMs: 500, maxBodyBytes: 10000,
  }));
  const response = await fetch(`${proxy}/predict`, { method: "POST", headers: { "content-type": "application/json" }, body: raw });
  assert.equal(response.status, 200);
  await response.body?.cancel();
  assert.equal(sink.records.requests.length, 1);
  assert(!JSON.stringify(sink.records.requests).includes("private-coupon"));
});

test("redirects and error responses are not converted into successful captures", async t => {
  const upstream = await listen(t, createServer((req, res) => {
    res.writeHead(req.url === "/redirect" ? 302 : 404, { location: "/missing", "content-type": "text/plain" });
    res.end("not a JSON payload");
  }));
  const sink = new MemorySink();
  const proxy = await listen(t, createProxy({
    upstream, service: "order-kotlin", plan: baseline, privacyKey: key, sink, timeoutMs: 500, maxBodyBytes: 10000,
  }));
  const redirect = await fetch(`${proxy}/redirect`, { redirect: "manual" });
  assert.equal(redirect.status, 302);
  assert.equal(redirect.headers.get("location"), "/missing");
  assert.equal(await redirect.text(), "not a JSON payload");
  const missing = await fetch(`${proxy}/orders/1001`);
  assert.equal(missing.status, 404);
  await missing.body?.cancel();
  assert.equal(sink.records.responses.length, 0);
});

test("upstream timeouts, malformed JSON, body limits and disk failures fail visibly", async t => {
  for (const scenario of ["timeout", "json", "size", "disk"] as const) {
    await t.test(scenario, async child => {
      const upstream = await listen(child, createServer((_req, res) => {
        if (scenario === "timeout") return;
        res.writeHead(200, { "content-type": "application/json" });
        res.end(scenario === "json" ? '{"total":1,"total":2}' : JSON.stringify(order));
      }));
      const sink = new MemorySink();
      if (scenario === "disk") sink.write = async () => { throw new Error("disk full"); };
      const proxy = await listen(child, createProxy({
        upstream, service: "order-kotlin", plan: baseline, privacyKey: key, sink,
        timeoutMs: 50, maxBodyBytes: scenario === "size" ? 10 : 10000,
      }));
      const response = await fetch(`${proxy}/orders/1`, { signal: AbortSignal.timeout(2000) });
      assert.equal(response.status, scenario === "timeout" ? 504 : 502);
      await response.body?.cancel();
    });
  }
});

test("JSONL sink serializes concurrent writes, flushes, restricts files, and refuses reused run IDs", async () => {
  const directory = await mkdtemp(join(tmpdir(), "semdrift-proxy-"));
  try {
    const runId = "a".repeat(32);
    const sink = await JsonlSink.create(directory, runId, "order-kotlin");
    await Promise.all(Array.from({ length: 100 }, (_, index) => sink.write("responses", { index })));
    await sink.close();
    const path = join(directory, runId, "order-kotlin");
    const records = (await readFile(join(path, "responses.jsonl"), "utf8")).trim().split("\n").map(line => JSON.parse(line));
    assert.deepEqual(records.map(record => record.index), Array.from({ length: 100 }, (_, index) => index));
    assert.equal((await readdir(path)).length, 3);
    await assert.rejects(() => sink.write("responses", {}), /closed/);
    await assert.rejects(() => JsonlSink.create(directory, runId, "order-kotlin"));
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
});
