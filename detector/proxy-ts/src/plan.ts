import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import Ajv2020 from "ajv/dist/2020";
import Decimal from "decimal.js";
import { isObject, isScalar, parseJson, type JsonObject, type Scalar } from "./json";

export type Service = "order-kotlin" | "ml-python" | "gateway-ts";
export type Mutation =
  | { op: "scale"; path: string; factor: number }
  | { op: "offset"; path: string; value: number }
  | { op: "affine"; path: string; factor: number; offset: number }
  | { op: "round"; path: string; decimals: number }
  | { op: "clip"; path: string; minimum: number; maximum: number }
  | { op: "sampled_set"; path: string; value: Scalar; key: string; probability: number; salt: number }
  | { op: "set"; path: string; value: Scalar }
  | { op: "copy"; path: string; from: string }
  | { op: "map_values"; path: string; mappings: { from: Scalar; to: Scalar }[]; on_unmapped: "keep" }
  | { op: "reformat_timestamp"; path: string; format: "local_naive" | "fixed_offset"; offset_minutes: number }
  | { op: "reformat_timestamp"; path: string; format: "unix_ms_string" | "date_only" }
  | { op: "truncate_timestamp"; path: string; precision: "day" | "hour" | "minute" }
  | { op: "shift_timestamp"; path: string; seconds: number };
export interface Plan {
  version: "0.1";
  target: { service: Service; operation_id: string; response_status: 200 } | null;
  mutations: Mutation[];
}

const root = resolve(__dirname, "../../../..");
const faultSchema = JSON.parse(readFileSync(resolve(root, "benchmark/schema/fault-catalog.schema.json"), "utf8"));
const contracts = JSON.parse(readFileSync(resolve(root, "benchmark/contracts/responses.schema.json"), "utf8"));
const ajv = new Ajv2020({ allowUnionTypes: true });
const { mutation, scalar, pointer, target } = faultSchema.$defs;
const validPlan = ajv.compile<Plan>({
  type: "object", additionalProperties: false, required: ["version", "target", "mutations"],
  $defs: { mutation, scalar, pointer, target },
  properties: {
    version: { const: "0.1" },
    target: { anyOf: [{ type: "null" }, { $ref: "#/$defs/target" }] },
    mutations: { type: "array", items: { $ref: "#/$defs/mutation" } },
  },
  if: { properties: { target: { type: "null" } } },
  then: { properties: { mutations: { type: "array", maxItems: 0 } } },
  else: { properties: { mutations: { type: "array", minItems: 1 } } },
});
ajv.addSchema(contracts, "responses");
const validators = Object.fromEntries(
  (["order-kotlin", "ml-python", "gateway-ts"] as const).map(service => [
    service, ajv.compile({ $ref: `responses#/$defs/${service}` }),
  ]),
);
const ExactDecimal = Decimal.clone({ precision: 40 });

export function decodePointer(path: string): string {
  return path.slice(1).replace(/~1/g, "/").replace(/~0/g, "~");
}

export function parsePlan(text: string): Plan {
  const value = parseJson(text);
  if (!validPlan(value)) throw new Error("invalid_runtime_plan");
  const destinations = new Set<string>();
  for (const operation of value.mutations) {
    const key = decodePointer(operation.path);
    if (destinations.has(key)) throw new Error("conflicting_mutation_writes");
    destinations.add(key);
    if (operation.op === "clip" && operation.minimum > operation.maximum) throw new Error("inverted_clip_bounds");
    if (operation.op === "map_values") {
      const sources: Scalar[] = [];
      for (const mapping of operation.mappings) {
        if (sources.some(source => source === mapping.from)) throw new Error("duplicate_mapping_source");
        sources.push(mapping.from);
      }
    }
  }
  return value;
}

export function planHash(plan: Plan): string {
  return createHash("sha256").update(JSON.stringify(plan)).digest("hex");
}

export function validateBody(service: Service, body: unknown): asserts body is JsonObject {
  if (!isObject(body) || !validators[service]?.(body)) throw new Error("invalid_wire_body");
}

function dateValue(value: Scalar): Date {
  if (typeof value !== "string" || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$/.test(value) || value.startsWith("0000")) {
    throw new Error("invalid_timestamp_operand");
  }
  const date = new Date(value);
  if (!Number.isFinite(date.getTime()) || date.toISOString().replace(".000Z", "Z") !== value) {
    throw new Error("invalid_timestamp_operand");
  }
  return date;
}

function utcText(date: Date): string {
  const text = date.toISOString().replace(".000Z", "Z");
  if (!/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$/.test(text) || text.startsWith("0000")) {
    throw new Error("timestamp_out_of_range");
  }
  return text;
}

export function mutate(body: JsonObject, operations: Mutation[]): JsonObject {
  const writes = new Map<string, Scalar>();
  for (const operation of operations) {
    const key = decodePointer(operation.path);
    if (writes.has(key) || !Object.hasOwn(body, key) || !isScalar(body[key])) {
      throw new Error("invalid_mutation_operand");
    }
    const original = body[key];
    if (!isScalar(original)) throw new Error("invalid_mutation_operand");
    let value: Scalar;
    switch (operation.op) {
      case "scale":
      case "offset":
      case "affine":
      case "round":
      case "clip": {
        if (typeof original !== "number") throw new Error("numeric_operand_required");
        const decimal = new ExactDecimal(original);
        let result: Decimal;
        if (operation.op === "scale") result = decimal.mul(operation.factor);
        else if (operation.op === "offset") result = decimal.add(operation.value);
        else if (operation.op === "affine") result = decimal.mul(operation.factor).add(operation.offset);
        else if (operation.op === "round") result = decimal.toDecimalPlaces(operation.decimals, Decimal.ROUND_HALF_UP);
        else {
          if (operation.minimum > operation.maximum) throw new Error("inverted_clip_bounds");
          result = ExactDecimal.min(ExactDecimal.max(decimal, operation.minimum), operation.maximum);
        }
        value = result.toNumber();
        if (!Number.isFinite(value) || (Number.isInteger(value) && !Number.isSafeInteger(value))) {
          throw new Error("mutation_number_out_of_range");
        }
        break;
      }
      case "set": value = operation.value; break;
      case "sampled_set": {
        const source = body[decodePointer(operation.key)];
        if (typeof source !== "string") throw new Error("string_sampling_key_required");
        const digest = createHash("sha256").update(`semdrift-sample-v1|${operation.salt}|${source}`).digest("hex");
        const selected = Number.parseInt(digest.slice(0, 13), 16) / 2 ** 52 < operation.probability;
        value = selected ? operation.value : original;
        break;
      }
      case "copy": {
        const source = decodePointer(operation.from);
        const operand = body[source];
        if (!Object.hasOwn(body, source) || !isScalar(operand)) throw new Error("invalid_copy_operand");
        value = operand;
        break;
      }
      case "map_values": {
        const mapping = operation.mappings.find(item => item.from === original);
        value = mapping ? mapping.to : original;
        break;
      }
      case "truncate_timestamp": {
        const date = dateValue(original);
        if (operation.precision === "day") date.setUTCHours(0, 0, 0, 0);
        else if (operation.precision === "hour") date.setUTCMinutes(0, 0, 0);
        else date.setUTCSeconds(0, 0);
        value = utcText(date);
        break;
      }
      case "shift_timestamp":
        value = utcText(new Date(dateValue(original).getTime() + operation.seconds * 1000));
        break;
      case "reformat_timestamp": {
        const date = dateValue(original);
        if (operation.format === "unix_ms_string") value = String(date.getTime());
        else if (operation.format === "date_only") value = utcText(date).slice(0, 10);
        else if (operation.format === "fixed_offset") {
          const offset = operation.offset_minutes;
          value = utcText(date).slice(0, -1) + (offset >= 0 ? "+" : "-") +
            String(Math.floor(Math.abs(offset) / 60)).padStart(2, "0") + ":" + String(Math.abs(offset) % 60).padStart(2, "0");
        } else if (operation.format === "local_naive") {
          value = utcText(new Date(date.getTime() + operation.offset_minutes * 60000)).slice(0, -1);
        } else throw new Error("unsupported_timestamp_format");
        break;
      }
    }
    writes.set(key, value);
  }
  return { ...structuredClone(body), ...Object.fromEntries(writes) };
}
