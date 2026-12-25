// A bounded, anonymous heartbeat check. No market subscriptions or exchange actions.
import { writeFile } from "node:fs/promises";
import { once } from "node:events";
import { setTimeout as wait } from "node:timers/promises";

const endpoint = "wss://api.hyperliquid.xyz/ws";
const count = 24;
const spacingMs = 500;
const output = process.argv[2];
if (!output || process.argv.length !== 3) throw new Error("Specify a new output file");
const response = (socket, event) => once(socket, event, {signal: AbortSignal.timeout(5000)});

const start = new Date();
const socket = new WebSocket(endpoint);
const samples = [];
try {
  await response(socket, "open");
  for (let i = 0; i < count; i++) {
    if (i) await wait(spacingMs);
    const pong = response(socket, "message");
    const sent = performance.now();
    socket.send('{"method":"ping"}');
    const [reply] = await pong;
    const elapsed = performance.now() - sent;
    if (JSON.parse(reply.data).channel !== "pong") throw new Error("Unexpected heartbeat response");
    samples.push(Math.round(elapsed * 100) / 100);
  }
} finally {
  socket.close();
}
const ordered = [...samples].sort((a, b) => a - b);
const report = {
  measurement: "public_websocket_heartbeat_round_trip", endpoint, start_utc: start.toISOString(),
  spacing_ms: spacingMs, round_trip_ms: samples,
  median_ms: (ordered[count / 2 - 1] + ordered[count / 2]) / 2,
  nearest_rank_p95_ms: ordered[Math.ceil(0.95 * count) - 1],
};
await writeFile(output, JSON.stringify(report, null, 2) + "\n", {flag: "wx"});
console.log(count, "heartbeats. Median", report.median_ms, "ms. p95", report.nearest_rank_p95_ms, "ms.");
