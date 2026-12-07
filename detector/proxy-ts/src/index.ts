import { readFileSync } from "node:fs";
import { join } from "node:path";
import { parsePlan, type Service } from "./plan";
import { createProxy } from "./server";
import { JsonlSink } from "./sink";

async function main(): Promise<void> {
  const service = process.env.CAPTURE_SERVICE;
  if (service !== "order-kotlin" && service !== "ml-python" && service !== "gateway-ts") {
    throw new Error("CAPTURE_SERVICE must name a supported boundary");
  }
  const upstream = process.env.UPSTREAM_URL;
  const runId = process.env.CAPTURE_RUN_ID;
  const planText = process.env.RUNTIME_PLAN;
  if (!upstream || !runId || !planText) throw new Error("Missing required capture configuration");
  const directory = process.env.CAPTURE_DIR ?? "/data";
  const plan = parsePlan(planText);
  const privacyKey = readFileSync(join(directory, ".hmac-key"));
  const sink = await JsonlSink.create(directory, runId, service);
  const server = createProxy({
    service: service satisfies Service, upstream, plan, privacyKey, sink,
    timeoutMs: 1200, maxBodyBytes: 1024 * 1024,
  });
  server.listen(8080, "0.0.0.0", () => console.log(JSON.stringify({ event: "proxy_ready", service })));
  let stopping = false;
  for (const signal of ["SIGINT", "SIGTERM"] as const) {
    process.on(signal, () => {
      if (stopping) return;
      stopping = true;
      server.close(error => {
        sink.close().then(() => { if (error) process.exitCode = 1; }, failure => {
          console.error("capture_flush_failed");
          process.exitCode = 1;
        });
      });
      server.closeIdleConnections();
    });
  }
}

main().catch(() => {
  console.error("proxy_startup_failed");
  process.exitCode = 1;
});
