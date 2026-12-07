import { createGateway } from "./server";

const portText = process.env.PORT ?? "8080";
if (!/^[0-9]+$/.test(portText) || Number(portText) < 1 || Number(portText) > 65535) {
  throw new Error("PORT must be an integer from 1 to 65535");
}
const server = createGateway({
  orderUrl: process.env.ORDER_URL ?? "http://order-kotlin:8080",
  mlUrl: process.env.ML_URL ?? "http://ml-python:8080",
  timeoutMs: 1500,
  seed: process.env.SEMDRIFT_SEED ?? "20261206",
});
server.listen(Number(portText), "0.0.0.0", () => console.log(`gateway_listening port=${portText}`));
for (const signal of ["SIGINT", "SIGTERM"] as const) {
  process.on(signal, () => {
    server.close();
    server.closeIdleConnections();
  });
}
