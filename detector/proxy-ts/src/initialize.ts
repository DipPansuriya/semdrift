import { randomBytes } from "node:crypto";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const directory = process.env.CAPTURE_DIR ?? "/data";
mkdirSync(directory, { recursive: true, mode: 0o700 });
const path = join(directory, ".hmac-key");
try {
  writeFileSync(path, randomBytes(32), { flag: "wx", mode: 0o600 });
} catch (error) {
  if (!(error instanceof Error && "code" in error && error.code === "EEXIST")) throw error;
}
if (readFileSync(path).length !== 32) throw new Error("Invalid existing capture key");
console.log("capture_key_ready");
