import { createHmac } from "node:crypto";
import { isObject, type Json, type JsonObject } from "./json";
import type { Service } from "./plan";

const orderFields = new Set([
  "subtotal", "tax", "total", "currency", "created_at", "updated_at",
  "latency_ms", "risk_score", "status", "coupon_code",
]);
const predictionFields = new Set(["risk_score", "prediction", "lower_bound", "upper_bound"]);
const timeShape = /^(?:\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)?|[+-]?\d{10,16})$/;

export function sanitize(service: Service, body: JsonObject, key: Buffer): JsonObject {
  if (key.length !== 32) throw new Error("invalid_privacy_key");
  function scalar(name: string, value: Json): Json {
    if (value === null || typeof value === "number" || typeof value === "boolean" || value === "") return value;
    if (typeof value !== "string") throw new Error("unsupported_capture_value");
    if ((name === "status" && ["APPROVED", "DECLINED"].includes(value)) || (name === "currency" && value === "USD")) {
      return value;
    }
    if ((name === "routing_bucket" && ["A", "B"].includes(value)) ||
        (name === "audit_bucket" && ["X", "Y"].includes(value))) return value;
    if (["created_at", "updated_at"].includes(name) && timeShape.test(value)) return value;
    return "hmac:" + createHmac("sha256", key).update("semdrift-capture-v1\0" + value).digest("hex");
  }
  function select(input: JsonObject, allowed: Set<string>): JsonObject {
    return Object.fromEntries(Object.entries(input).filter(([name]) => allowed.has(name)).map(
      ([name, value]) => [name, scalar(name, value)],
    ));
  }
  if (service === "order-kotlin") return select(body, orderFields);
  if (service === "ml-python") return select(body, predictionFields);
  if (!isObject(body.order) || !isObject(body.prediction) || typeof body.latency_ms !== "number") {
    throw new Error("invalid_gateway_capture");
  }
  return {
    order: select(body.order, orderFields),
    prediction: select(body.prediction, predictionFields),
    latency_ms: body.latency_ms,
    ...select(body, new Set(["routing_bucket", "audit_bucket"])),
  };
}
