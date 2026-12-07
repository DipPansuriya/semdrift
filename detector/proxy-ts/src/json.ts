import { parseTree, type Node, type ParseError } from "jsonc-parser";

export type Scalar = string | number | boolean | null;
export type Json = Scalar | Json[] | JsonObject;
export interface JsonObject { [key: string]: Json }

export function isObject(value: unknown): value is JsonObject {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

export function isScalar(value: unknown): value is Scalar {
  return value === null || ["string", "number", "boolean"].includes(typeof value);
}

export function parseJson(text: string): Json {
  const errors: ParseError[] = [];
  const root = parseTree(text, errors, { disallowComments: true, allowTrailingComma: false });
  if (!root || errors.length) throw new Error("invalid_json");
  function validate(node: Node, depth = 0): void {
    if (depth > 64) throw new Error("json_depth_limit");
    if (node.type === "number" && (!Number.isFinite(node.value) ||
      (Number.isInteger(node.value) && !Number.isSafeInteger(node.value)))) {
      throw new Error("unsupported_json_number");
    }
    if (node.type === "object") {
      const keys = new Set<string>();
      for (const property of node.children ?? []) {
        const key: unknown = property.children?.[0]?.value;
        if (typeof key !== "string" || keys.has(key)) throw new Error("duplicate_json_key");
        keys.add(key);
      }
    }
    for (const child of node.children ?? []) validate(child, depth + 1);
  }
  validate(root);
  // The parser tree has been checked for JSON syntax, finite numbers, depth, and unique keys.
  return JSON.parse(text);
}
