import assert from "node:assert/strict";
import test from "node:test";
import { bookTime, calibration, checkClock, parseSntp, sample } from "../scripts/probe-tsla-route.mjs";

test("SNTP keeps only millisecond timing values and checks the named source", () => {
  const parse = text => parseSntp(text, "time.apple.com");
  assert.deepEqual(parse("-0.145123 +/- 0.012500 time.apple.com 192.0.2.1\n"),
    {offset_ms: -145.123, uncertainty_ms: 12.5});
  for (const bad of ["", "+0.100 +/- 0.005 bad", "+0.100 +/- 0.000 time.apple.com",
    "+0.100 +/- 0.115 time.apple.com", "+12.00 +/- 0.015 time.apple.com"]) {
    assert.throws(() => parse(bad));
  }
});

test("bracket uncertainty covers both sources and detects drift and local clock jumps", () => {
  const reading = offset_ms => ({offset_ms, uncertainty_ms: 4});
  const before = {apple: reading(100), google: reading(102)};
  const after = {apple: reading(104), google: reading(106)};
  assert.deepEqual(calibration(before, after), {before, after, offset_ms: 103, uncertainty_ms: 9});
  assert.throws(() => calibration(before, {...after, apple: reading(109)}));
  assert.throws(() => calibration(before, {...after, google: {offset_ms: 111, uncertainty_ms: 20}}));
  checkClock(300, 300.7);
  assert.throws(() => checkClock(306, 300.7));
  assert.throws(() => checkClock(299, 305));
});

test("accept only a matching TSLA book response", () => {
  const reply = (id, coin, time) => ({
    channel: "post", data: {id, response: {
      type: "info", payload: {type: "l2Book", data: {coin, time}},
    }},
  });
  assert.equal(bookTime(reply(1, "xyz:TSLA", 900), 1), 900);
  for (const bad of [null, {channel: "pong"}, reply(2, "xyz:TSLA", 900),
    reply(1, "xyz:AAPL", 900), reply(1, "xyz:TSLA", "900")]) {
    assert.throws(() => bookTime(bad, 1));
  }
});

const pair = {
  binance: {time: 10000, receipt: 10030.125, rtt: 250},
  hl: {time: 9500, receipt: 10010.25, rtt: 230},
};

test("positive correction adds to both ages, leaving round trips unchanged", () => {
  assert.deepEqual(sample(pair, 100), {
    binance_rtt_ms: 250, binance_age_ms: 130.125, hl_rtt_ms: 230, hl_book_age_ms: 610.25,
  });
});

test("reject malformed or regressing times, stale responses, negative ages and bad round trips", () => {
  const changes = [
    ["hl", {time: 10111}], ["hl", {receipt: 75000}], ["hl", {rtt: 0}],
    ["binance", {time: 10131}], ["binance", {time: 9879}], ["binance", {time: 10000.25}],
    ["binance", {rtt: Infinity}], ["binance", {time: null}], ["binance", {receipt: NaN}],
  ];
  for (const [venue, values] of changes) {
    assert.throws(() => sample({...pair, [venue]: {...pair[venue], ...values}}, 100));
  }
  assert.throws(() => sample(pair, 100, {...pair, hl: {...pair.hl, time: 9501}}));
});
