import assert from "node:assert/strict";
import { once } from "node:events";
import { createServer, type Server } from "node:http";
import test, { type TestContext } from "node:test";
import { createGateway } from "../src/server";

const order = {
  subtotal: 2500, tax: 200, total: 2700, currency: "USD",
  created_at: "2026-01-15T12:00:00Z", updated_at: "2026-01-15T12:01:00Z",
  latency_ms: 173.125, risk_score: 0.3, status: "APPROVED", coupon_code: null,
};
const prediction = { risk_score: 0.3, prediction: 108, lower_bound: 86.4, upper_bound: 129.6 };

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

test("gateway forwards the actual order and returns deterministic aggregation", async t => {
  const received: unknown[] = [];
  const upstream = await listen(t, createServer(async (req, res) => {
    res.setHeader("content-type", "application/json");
    if (req.url === "/health") {
      res.end(JSON.stringify({ status: "ok" }));
    } else if (req.url === "/orders/1") {
      res.end(JSON.stringify(order));
    } else {
      assert.equal(req.url, "/predict");
      assert.equal(req.method, "POST");
      const chunks = [];
      for await (const chunk of req) chunks.push(chunk);
      received.push(JSON.parse(Buffer.concat(chunks).toString()));
      res.end(JSON.stringify(prediction));
    }
  }));
  const gateway = await listen(t, createGateway({ orderUrl: upstream, mlUrl: upstream, timeoutMs: 500 }));
  for (let i = 0; i < 2; i++) {
    const response = await fetch(`${gateway}/orders/1/quote`);
    assert.equal(response.status, 200);
    assert.deepEqual(await response.json(), { order, prediction, latency_ms: 173.125, routing_bucket: "A", audit_bucket: "X" });
  }
  assert.deepEqual(received, [order, order]);
  const health = await fetch(`${gateway}/health`);
  assert.equal(health.status, 200);
  assert.deepEqual(await health.json(), { status: "ok", services: { "order-kotlin": "ok", "ml-python": "ok" } });
});

test("invalid routes and IDs do not call dependencies; unknown orders return 404", async t => {
  let calls = 0;
  const upstream = await listen(t, createServer((_req, res) => {
    calls++;
    res.writeHead(404);
    res.end();
  }));
  const gateway = await listen(t, createGateway({ orderUrl: upstream, mlUrl: upstream, timeoutMs: 500 }));
  for (const id of ["0", "abc", "01", "99999999999999"]) {
    const response = await fetch(`${gateway}/orders/${id}/quote`);
    assert.equal(response.status, 400);
    await response.body?.cancel();
  }
  assert.equal(calls, 0);
  assert.equal((await fetch(`${gateway}/missing`)).status, 404);
  assert.equal((await fetch(`${gateway}/orders/1/quote`, { method: "POST" })).status, 405);
  assert.equal((await fetch(`${gateway}/orders/1001/quote`)).status, 404);
  assert.equal(calls, 1);
});

test("malformed upstream success is a 502, not a successful quote", async t => {
  const upstream = await listen(t, createServer((_req, res) => res.end('{"total":"bad"}')));
  const gateway = await listen(t, createGateway({ orderUrl: upstream, mlUrl: upstream, timeoutMs: 500 }));
  const response = await fetch(`${gateway}/orders/1/quote`);
  assert.equal(response.status, 502);
  assert.deepEqual(await response.json(), { error: "upstream_unavailable" });
});

test("prediction failures and dependency health failures are surfaced", async t => {
  const upstream = await listen(t, createServer((req, res) => {
    if (req.url === "/orders/1") {
      res.end(JSON.stringify(order));
    } else {
      res.writeHead(500);
      res.end();
    }
  }));
  const gateway = await listen(t, createGateway({ orderUrl: upstream, mlUrl: upstream, timeoutMs: 500 }));
  assert.equal((await fetch(`${gateway}/orders/1/quote`)).status, 502);
  assert.equal((await fetch(`${gateway}/health`)).status, 503);
});

test("a hung upstream times out instead of hanging the quote", async t => {
  const upstream = await listen(t, createServer(() => {}));
  const gateway = await listen(t, createGateway({ orderUrl: upstream, mlUrl: upstream, timeoutMs: 50 }));
  const response = await fetch(`${gateway}/orders/1/quote`, { signal: AbortSignal.timeout(2000) });
  assert.equal(response.status, 502);
});
