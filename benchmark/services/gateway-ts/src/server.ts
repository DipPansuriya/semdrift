import { readFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import { resolve } from "node:path";
import Ajv2020 from "ajv/dist/2020";

interface Order {
  subtotal: number;
  tax: number;
  total: number;
  currency: string;
  created_at: string;
  updated_at: string;
  latency_ms: number;
  risk_score: number;
  status: string;
  coupon_code: string | null;
}

interface Prediction {
  risk_score: number;
  prediction: number;
  lower_bound: number;
  upper_bound: number;
}

export interface GatewayConfig {
  orderUrl: string;
  mlUrl: string;
  timeoutMs: number;
  seed?: string;
}

const contracts = JSON.parse(readFileSync(resolve(__dirname, "../../../../contracts/responses.schema.json"), "utf8"));
const ajv = new Ajv2020();
ajv.addSchema(contracts, "responses");
const validOrder = ajv.compile<Order>({ $ref: "responses#/$defs/order-kotlin" });
const validPrediction = ajv.compile<Prediction>({ $ref: "responses#/$defs/ml-python" });

class UpstreamError extends Error {}
class OrderNotFound extends Error {}

function send(response: ServerResponse, status: number, body: unknown): void {
  response.writeHead(status, { "content-type": "application/json; charset=utf-8" });
  response.end(JSON.stringify(body));
}

export function createGateway(config: GatewayConfig) {
  for (const url of [config.orderUrl, config.mlUrl]) {
    if (!["http:", "https:"].includes(new URL(url).protocol)) {
      throw new Error("Upstream URLs must use HTTP or HTTPS");
    }
  }
  if (!Number.isSafeInteger(config.timeoutMs) || config.timeoutMs <= 0) {
    throw new Error("timeoutMs must be a positive integer");
  }

  async function fetchJson(url: string, init: RequestInit = {}, orderLookup = false): Promise<unknown> {
    try {
      const response = await fetch(url, { ...init, signal: AbortSignal.timeout(config.timeoutMs) });
      if (orderLookup && response.status === 404) {
        await response.body?.cancel();
        throw new OrderNotFound("unknown_order");
      }
      if (!response.ok) {
        await response.body?.cancel();
        throw new UpstreamError(`Upstream returned HTTP ${response.status}`);
      }
      return await response.json();
    } catch (error) {
      if (error instanceof OrderNotFound || error instanceof UpstreamError) throw error;
      throw new UpstreamError("Upstream request failed", { cause: error });
    }
  }

  async function handle(request: IncomingMessage, response: ServerResponse): Promise<void> {
    if (request.method !== "GET") {
      response.setHeader("allow", "GET");
      send(response, 405, { error: "method_not_allowed" });
      return;
    }
    const path = new URL(request.url ?? "/", "http://gateway").pathname;
    if (path === "/health") {
      const checks = await Promise.all([
        fetchJson(new URL("/health", config.orderUrl).href),
        fetchJson(new URL("/health", config.mlUrl).href),
      ]);
      if (!checks.every(body => typeof body === "object" && body !== null && "status" in body && body.status === "ok")) {
        throw new UpstreamError("Dependency reported unhealthy");
      }
      send(response, 200, { status: "ok", services: { "order-kotlin": "ok", "ml-python": "ok" } });
      return;
    }
    const match = /^\/orders\/([^/]+)\/quote$/.exec(path);
    if (!match) {
      send(response, 404, { error: "not_found" });
      return;
    }
    const orderId = match[1];
    if (!orderId || !/^[1-9][0-9]{0,3}$/.test(orderId)) {
      send(response, 400, { error: "invalid_order_id" });
      return;
    }
    const order = await fetchJson(new URL(`/orders/${orderId}`, config.orderUrl).href, {}, true);
    if (!validOrder(order)) throw new UpstreamError("Order response violates the wire schema");
    const prediction = await fetchJson(new URL("/predict", config.mlUrl).href, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(order),
    });
    if (!validPrediction(prediction)) throw new UpstreamError("Prediction response violates the wire schema");
    // Synthetic benchmark field; actual transport latency is measured separately.
    const bucket = (field: string, values: string[]) => {
      const digest = createHash("sha256").update(`semdrift-v1|${config.seed ?? "20261206"}|${orderId}|${field}|0`).digest();
      return values[digest[0]! % 2];
    };
    send(response, 200, {
      order, prediction, latency_ms: order.latency_ms,
      routing_bucket: bucket("routing_bucket", ["A", "B"]),
      audit_bucket: bucket("audit_bucket", ["X", "Y"]),
    });
  }

  return createServer((request, response) => {
    handle(request, response).catch((error: unknown) => {
      if (error instanceof OrderNotFound) {
        send(response, 404, { error: "unknown_order" });
        return;
      }
      console.error("gateway_request_failed", error);
      if (error instanceof UpstreamError) {
        const health = new URL(request.url ?? "/", "http://gateway").pathname === "/health";
        send(response, health ? 503 : 502, { error: "upstream_unavailable" });
      } else {
        send(response, 500, { error: "internal_error" });
      }
    });
  });
}
