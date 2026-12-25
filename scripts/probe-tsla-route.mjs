// Finite, anonymous timing check for Node 22 on macOS. No subscriptions or orders.
import { execFile } from "node:child_process";
import { once } from "node:events";
import { writeFile } from "node:fs/promises";
import { Agent, get } from "node:https";
import { setTimeout as wait } from "node:timers/promises";
import { pathToFileURL } from "node:url";
import { promisify } from "node:util";

const count = 24;
const spacingMs = 500;
const timeoutMs = 5000;
const round = ms => Math.round(ms * 1000) / 1000;

export function parseSntp(text, host) {
  const match = /^([+-]\d+\.\d+)\s+\+\/-\s+(\d+\.\d+)\s+(\S+)/.exec(text.trim());
  if (!match || match[3] !== host) throw new Error("Unrecognized SNTP reply");
  const offset_ms = round(Number(match[1]) * 1000);
  const uncertainty_ms = round(Number(match[2]) * 1000);
  if (Math.abs(offset_ms) > 10000 || uncertainty_ms <= 0 || uncertainty_ms > 100) {
    throw new Error("Unusable SNTP correction");
  }
  return {offset_ms, uncertainty_ms};
}

async function bracket() {
  const read = async host => {
    // macOS sntp is read-only without -s or -S. Discard addresses and all diagnostics.
    const {stdout} = await promisify(execFile)("/usr/bin/sntp", ["-t", "3", host], {timeout: timeoutMs});
    return parseSntp(stdout, host);
  };
  const [apple, google] = await Promise.all([read("time.apple.com"), read("time.google.com")]);
  return {apple, google};
}

export function calibration(before, after) {
  const readings = [before.apple, before.google, after.apple, after.google];
  const lower = Math.max(...readings.map(r => r.offset_ms - r.uncertainty_ms));
  const upper = Math.min(...readings.map(r => r.offset_ms + r.uncertainty_ms));
  const offsets = readings.map(r => r.offset_ms);
  if (lower > upper || Math.max(...offsets) - Math.min(...offsets) > 10) {
    throw new Error("Inconsistent clock readings");
  }
  const offset_ms = round(offsets.reduce((sum, x) => sum + x, 0) / readings.length);
  // Enclose every source interval and allow 2 ms for integer timestamps.
  const radius = Math.max(...readings.map(r => Math.abs(r.offset_ms - offset_ms) + r.uncertainty_ms));
  return {before, after, offset_ms, uncertainty_ms: round(radius + 2)};
}

export function checkClock(wallMs, elapsedMs) {
  if (!(elapsedMs >= 0 && Math.abs(wallMs - elapsedMs) <= 3)) {
    throw new Error("Local wall clock jumped during probe");
  }
}

export function bookTime(reply, id) {
  const response = reply?.data?.response;
  const book = response?.payload?.data;
  if (reply?.channel !== "post" || reply?.data?.id !== id || response?.type !== "info" ||
      response.payload?.type !== "l2Book" || book?.coin !== "xyz:TSLA" || !Number.isSafeInteger(book.time)) {
    throw new Error("Unexpected Hyperliquid book response");
  }
  return book.time;
}

export function sample({binance, hl}, correction, previous) {
  for (const [venue, reading] of Object.entries({binance, hl})) {
    if (!Number.isSafeInteger(reading.time) || reading.time <= 0 ||
        !Number.isFinite(reading.receipt) || !(reading.rtt > 0 && reading.rtt <= timeoutMs) ||
        (previous && reading.time < previous[venue].time)) {
      throw new Error("Invalid route timing");
    }
  }
  const binanceAge = binance.receipt + correction - binance.time;
  const bookAge = hl.receipt + correction - hl.time;
  // Binance returns request-time server time. The book can predate our request.
  if (!(binanceAge >= 0 && binanceAge <= binance.rtt && bookAge >= 0 && bookAge <= 60000)) {
    throw new Error("Implausible remote timestamp");
  }
  return {
    binance_rtt_ms: round(binance.rtt), binance_age_ms: round(binanceAge),
    hl_rtt_ms: round(hl.rtt), hl_book_age_ms: round(bookAge),
  };
}

function serverTime(agent, warmup) {
  return new Promise((resolve, reject) => {
    const options = {agent, signal: AbortSignal.timeout(timeoutMs)};
    const request = get("https://fapi.binance.com/fapi/v1/time", options, response => {
      if (response.statusCode !== 200 || (!warmup && !request.reusedSocket)) {
        response.resume();
        reject(new Error("Binance timing endpoint unavailable or connection changed"));
        return;
      }
      let body = "";
      response.setEncoding("utf8");
      response.on("data", chunk => { body += chunk; });
      response.on("error", reject);
      response.on("end", () => {
        try {
          resolve(JSON.parse(body)?.serverTime);
        } catch {
          reject(new Error("Unexpected Binance time response"));
        }
      });
    });
    request.on("error", reject);
  });
}

async function snapshot(socket, id) {
  const message = once(socket, "message", {signal: AbortSignal.timeout(timeoutMs)});
  socket.send(JSON.stringify({
    method: "post", id, request: {type: "info", payload: {type: "l2Book", coin: "xyz:TSLA"}},
  }));
  const [reply] = await message;
  return bookTime(JSON.parse(reply.data), id);
}

async function measure() {
  const origin = Date.now();
  const start = performance.now();
  const now = () => {
    const elapsed = performance.now() - start;
    checkClock(Date.now() - origin, elapsed);
    return elapsed;
  };
  const timed = async request => {
    const sent = now();
    const time = await request();
    const received = now();
    return {time, receipt: origin + received, rtt: received - sent};
  };
  const before = await bracket();
  const agent = new Agent({keepAlive: true, maxSockets: 1});
  const socket = new WebSocket("wss://api.hyperliquid.xyz/ws");
  const pairs = [];
  let first;
  try {
    await once(socket, "open", {signal: AbortSignal.timeout(timeoutMs)});
    for (let id = 0; id <= count; id++) {
      if (id) await wait(spacingMs);
      if (id === 1) first = origin + now();
      const [binance, hl] = await Promise.all([
        timed(() => serverTime(agent, id === 0)),
        timed(() => snapshot(socket, id)),
      ]);
      pairs.push({binance, hl});
    }
  } finally {
    agent.destroy();
    socket.close();
  }
  const clock = calibration(before, await bracket());
  now();
  // Validate both connections' warmup responses, then exclude them.
  const samples = pairs.map((pair, i) => sample(pair, clock.offset_ms, pairs[i - 1])).slice(1);
  return {
    measurement: "public_tsla_route", start_utc: new Date(first + clock.offset_ms).toISOString(),
    spacing_ms: spacingMs, clock, samples,
  };
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  if (process.argv.length !== 3) throw new Error("Specify a new output file");
  const report = await measure();
  await writeFile(process.argv[2], JSON.stringify(report, null, 2) + "\n", {flag: "wx"});
  console.log(count, "paired route measurements saved");
}
