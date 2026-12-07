import { Agent as HttpAgent, createServer, request as httpRequest, type IncomingMessage, type OutgoingHttpHeaders } from "node:http";
import { Agent as HttpsAgent, request as httpsRequest } from "node:https";
import { performance } from "node:perf_hooks";
import { parseJson, type JsonObject } from "./json";
import { mutate, planHash, validateBody, type Plan, type Service } from "./plan";
import { sanitize } from "./privacy";
import type { Sink } from "./sink";

export interface ProxyConfig {
  upstream: string;
  service: Service;
  plan: Plan;
  privacyKey: Buffer;
  sink: Sink;
  timeoutMs: number;
  maxBodyBytes: number;
}

const boundaries = {
  "order-kotlin": { method: "GET", path: /^\/orders\/[^/]+$/, operation: "getOrder" },
  "ml-python": { method: "POST", path: /^\/predict$/, operation: "predict" },
  "gateway-ts": { method: "GET", path: /^\/orders\/[^/]+\/quote$/, operation: "getQuote" },
};
const hopHeaders = ["connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer", "transfer-encoding", "upgrade"];

class ProxyError extends Error {
  constructor(readonly status: number, readonly code: string) { super(code); }
}

function headers(source: IncomingMessage["headers"]): OutgoingHttpHeaders {
  const excluded = new Set([...hopHeaders, ...(source.connection ?? "").toLowerCase().split(",").map(value => value.trim())]);
  return Object.fromEntries(Object.entries(source).filter(([name, value]) => !excluded.has(name) && value !== undefined));
}

async function bodyBytes(message: IncomingMessage, limit: number): Promise<Buffer> {
  const chunks: Buffer[] = [];
  let length = 0;
  for await (const chunk of message) {
    const bytes = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
    length += bytes.length;
    if (length > limit) throw new ProxyError(502, "body_limit_exceeded");
    chunks.push(bytes);
  }
  return Buffer.concat(chunks);
}

function jsonBody(bytes: Buffer, messageHeaders: IncomingMessage["headers"]): JsonObject {
  if (messageHeaders["content-encoding"] && messageHeaders["content-encoding"] !== "identity") {
    throw new Error("unsupported_capture_encoding");
  }
  if (!/^application\/(?:[a-z0-9.+-]+\+)?json(?:;|$)/i.test(messageHeaders["content-type"] ?? "")) {
    throw new Error("json_content_type_required");
  }
  const value = parseJson(bytes.toString("utf8"));
  if (value === null || typeof value !== "object" || Array.isArray(value)) throw new Error("json_object_required");
  return value;
}

export function createProxy(config: ProxyConfig) {
  const upstream = new URL(config.upstream);
  if (!["http:", "https:"].includes(upstream.protocol) || upstream.username || upstream.password) {
    throw new Error("invalid_upstream");
  }
  if (!Number.isSafeInteger(config.timeoutMs) || config.timeoutMs <= 0 ||
      !Number.isSafeInteger(config.maxBodyBytes) || config.maxBodyBytes <= 0 ||
      config.privacyKey.length !== 32) throw new Error("invalid_proxy_configuration");
  const agent = upstream.protocol === "https:" ? new HttpsAgent({ keepAlive: true }) : new HttpAgent({ keepAlive: true });
  const boundary = boundaries[config.service];
  const hash = planHash(config.plan);

  async function forward(req: IncomingMessage, payload: Buffer, incoming: URL) {
    const target = new URL(upstream);
    target.pathname = incoming.pathname;
    target.search = incoming.search;
    const outgoing = headers(req.headers);
    outgoing.host = upstream.host;
    outgoing["accept-encoding"] = "identity";
    outgoing["content-length"] = payload.length;
    return new Promise<{ status: number; headers: IncomingMessage["headers"]; body: Buffer }>((resolve, reject) => {
      const send = upstream.protocol === "https:" ? httpsRequest : httpRequest;
      const request = send(target, { method: req.method, headers: outgoing, agent }, response => {
        bodyBytes(response, config.maxBodyBytes).then(body => {
          clearTimeout(timer);
          resolve({ status: response.statusCode ?? 502, headers: response.headers, body });
        }, error => {
          clearTimeout(timer);
          response.destroy();
          reject(error);
        });
      });
      const timer = setTimeout(() => request.destroy(new ProxyError(504, "upstream_timeout")), config.timeoutMs);
      request.on("error", error => { clearTimeout(timer); reject(error); });
      request.end(payload);
    });
  }

  const server = createServer((req, res) => {
    const start = performance.now();
    const requestTimer = setTimeout(() => req.destroy(new Error("request_timeout")), config.timeoutMs);
    const handle = async () => {
      let incoming: URL;
      try {
        incoming = new URL(req.url ?? "/", "http://capture");
      } catch {
        throw new ProxyError(400, "invalid_request_target");
      }
      const matched = req.method === boundary.method && boundary.path.test(incoming.pathname);
      const requestBody = await bodyBytes(req, config.maxBodyBytes);
      clearTimeout(requestTimer);
      const upstreamStart = performance.now();
      const response = await forward(req, requestBody, incoming);
      const upstreamEnd = performance.now();
      let output = response.body;
      let changed = false;
      const responseHeaders = headers(response.headers);
      if (matched && response.status === 200) {
        const original = jsonBody(response.body, response.headers);
        validateBody(config.service, original);
        const active = config.plan.target?.service === config.service &&
          config.plan.target.operation_id === boundary.operation;
        const candidate = active ? mutate(original, config.plan.mutations) : original;
        validateBody(config.service, candidate);
        changed = JSON.stringify(original) !== JSON.stringify(candidate);
        if (changed) {
          output = Buffer.from(JSON.stringify(candidate));
          for (const name of ["etag", "last-modified", "content-md5", "digest"]) delete responseHeaders[name];
        }
        const trace = {
          version: "0.1", service: config.service, operation: boundary.operation, status: 200,
          body: sanitize(config.service, candidate, config.privacyKey),
        };
        let capturedRequest;
        if (config.service === "ml-python") {
          const input = jsonBody(requestBody, req.headers);
          validateBody("order-kotlin", input);
          capturedRequest = {
            version: "0.1", service: config.service, operation: boundary.operation, direction: "request",
            body: sanitize("order-kotlin", input, config.privacyKey),
          };
        }
        const transformEnd = performance.now();
        if (capturedRequest) await config.sink.write("requests", capturedRequest);
        await config.sink.write("responses", trace);
        const captureEnd = performance.now();
        await config.sink.write("timings", {
          version: "0.1", service: config.service, operation: boundary.operation, status: response.status,
          plan_sha256: hash, mutated: changed,
          upstream_ms: upstreamEnd - upstreamStart,
          request_buffer_ms: upstreamStart - start,
          transform_ms: transformEnd - upstreamEnd,
          capture_ms: captureEnd - transformEnd,
          proxy_exclusive_ms: captureEnd - start - (upstreamEnd - upstreamStart),
          before_timing_log_ms: captureEnd - start,
          response_bytes: output.length,
        });
      }
      if (req.method !== "HEAD" && ![204, 304].includes(response.status)) responseHeaders["content-length"] = output.length;
      res.writeHead(response.status, responseHeaders);
      res.end(output);
    };
    handle().catch((error: unknown) => {
      clearTimeout(requestTimer);
      const status = error instanceof ProxyError ? error.status : 502;
      const code = error instanceof ProxyError ? error.code : "capture_or_upstream_failed";
      // Never log upstream bodies, request URLs, headers, or parser error values.
      console.error(JSON.stringify({ event: "proxy_failure", service: config.service, code }));
      if (!res.headersSent && !res.destroyed) {
        res.writeHead(status, { "content-type": "application/json" });
        res.end(JSON.stringify({ error: code }));
      } else {
        res.destroy();
      }
    });
  });
  server.on("close", () => agent.destroy());
  server.requestTimeout = config.timeoutMs;
  return server;
}
