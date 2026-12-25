"""Count TSLA requests around one V7 paper entry at two modeled delays."""

import argparse
import hashlib
import io
import json
import subprocess
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path


BASE = ("https://aws-public-blockchain.s3.amazonaws.com/v1.1/hyperliquid/mainnet/"
        "explorer_blocks/1200000000/1241600000")
SHARDS = {
    1241652700: "da5d6c41e515ee814aad86e9579245b2ef46589709571869f7edb19bff5d75a6",
    1241652800: "7fbdd55ce21aed750a9cb73bf6a47e7f3cbb38344db22de26096de03e78eea77",
}
V7 = Path("results/follow-up/tsla-v7-check.json")
V7_SHA256 = "eb91aa398de54a0b8577272fb441ad80bf72e28f01cd87d48c129ec144e06996"
ASSET = 110001  # 100000 + 10000 * perpDexs index 1 (xyz) + universe index 1 (TSLA)
DECISION_MS = 1796135848650
DELAYS = (100, 500)


def verified(path, digest):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"unexpected SHA-256 for {path.name}")
    return data


def decode(root):
    import msgpack

    for last, digest in SHARDS.items():
        raw = verified(root / f"{last}.rmp.lz4", digest)
        data = subprocess.run(["lz4", "-dc"], input=raw, stdout=subprocess.PIPE, check=True)
        stream = msgpack.Unpacker(io.BytesIO(data.stdout))
        if stream.read_array_header() != 100:
            raise ValueError("unexpected block count")
        for height in range(last - 99, last + 1):
            block = stream.unpack()
            if block["header"]["height"] != height:
                raise ValueError("wrong explorer shard height")
            yield block


def items(action):
    """Expand batches into individual requests. No attempt to infer acceptance."""
    kind = action["type"]
    if kind == "order":
        for order in action["orders"]:
            yield "new", order
    elif kind == "modify":
        yield "modify", action["order"]
    elif kind == "batchModify":
        for change in action["modifies"]:
            yield "modify", change["order"]
    elif kind in ("cancel", "cancelByCloid"):
        for cancel in action["cancels"]:
            yield kind, cancel


def activity(blocks):
    counts, tifs, users = Counter(), Counter(), set()
    # The exchange documents f on the cancellation action. Count it per TSLA item.
    # https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/exchange-endpoint
    flags = {kind: {"true": 0, "false": 0, "absent": 0} for kind in ("cancel", "cancelByCloid")}
    for block in blocks:
        for tx in block["txs"]:
            for action in tx["actions"]:
                for kind, item in items(action):
                    if item.get("a", item.get("asset")) != ASSET:
                        continue
                    if tx["error"] is not None:
                        counts["excluded"] += 1
                        continue
                    users.add(tx["user"])
                    counts[kind] += 1
                    if kind in flags:
                        key = "absent" if "f" not in action else {True: "true", False: "false"}[action["f"]]
                        flags[kind][key] += 1
                    else:
                        tifs[item["t"].get("limit", {}).get("tif", "other")] += 1
    return {
        "blocks": len(blocks), "first_height": blocks[0]["header"]["height"],
        "last_height": blocks[-1]["header"]["height"],
        "last_block_utc": blocks[-1]["header"]["block_time"] + "Z",
        "distinct_users": len(users), "new": counts["new"], "modify": counts["modify"],
        "new_and_modified_tif": dict(sorted(tifs.items())),
        "cancel_requests": counts["cancel"] + counts["cancelByCloid"],
        "cancel_by_numeric_id": counts["cancel"], "cancel_by_client_id": counts["cancelByCloid"],
        "cancel_f_by_action": flags,
        "excluded_items_in_errored_transactions": counts["excluded"],
    }


def match_times(ledger):
    day = ledger["by_day"]["2026-12-01"]
    decision = DECISION_MS * 1000  # V7 timestamps are microseconds
    order, = (o for o in day["fixed_orders"] if o["decision"] == decision)
    baseline = ledger["baseline_execution"]
    if ledger["symbol"] != "xyz:TSLA" or order["side"] != -1 or baseline["delay_ms"] != 500:
        raise ValueError("unexpected V7 submission")
    matches = {}
    for delay in DELAYS:
        trades = day["runs"]["v1"][str(delay)]["trades"]
        trade, = (t for t in trades if t["decision"] == decision)
        fill = order["delays"][str(delay)]
        ms = DECISION_MS + delay + fill["wait_ms"]
        if (trade["side"] != order["side"] or fill["outcome"] != "filled"
                or trade["size"] != fill["filled_lots"] * baseline["lot_size"]
                or trade["entry_time"] != ms * 1000):
            raise ValueError("fixed V7 submission and sequential paper trade disagree")
        matches[delay] = trade["entry_time"] // 1000
    return matches


def study(ledger, blocks):
    expected = match_times(ledger)
    selected, windows = [], {}
    previous = None
    for block in blocks:
        header = block["header"]
        height = header["height"]
        # V7 floors UTC timestamps to milliseconds. Keep precise headers for audit.
        elapsed = datetime.fromisoformat(header["block_time"][:23]) - datetime(1970, 1, 1)
        ms = elapsed // timedelta(milliseconds=1)
        if previous is None:
            if ms > DECISION_MS:
                raise ValueError("missing pre-decision block")
        elif height != previous[0] + 1 or ms <= previous[1]:
            raise ValueError("gap or time reversal in explorer blocks")
        previous = height, ms
        if ms <= DECISION_MS or len(windows) == len(expected):
            continue
        selected.append(block)
        for delay, match in expected.items():
            arrival = DECISION_MS + delay
            if str(delay) in windows or ms < arrival:
                continue
            if ms != match:
                raise ValueError("first eligible block disagrees with V7 match")
            windows[str(delay)] = {"arrival_ms": arrival, "v7_match_ms": match, **activity(selected)}
    if len(windows) != len(expected):
        raise ValueError("missing V7 match block")
    return {
        "mode": "paper_only_post_decision_diagnostic", "symbol": ledger["symbol"], "asset": ASSET,
        "shards": [{"url": f"{BASE}/{last}.rmp.lz4", "sha256": digest} for last, digest in SHARDS.items()],
        "v7_sha256": V7_SHA256, "decision_ms": DECISION_MS, "side": "short",
        "through_match_by_delay_ms": windows,
        "scope": "Both windows start after the same decision and include the simulated match block. "
                 "Requests cannot establish acceptance, queue position or actual fills.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shard-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    ledger = json.loads(verified(V7, V7_SHA256))
    report = study(ledger, decode(args.shard_root))
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x") as handle:
        json.dump(report, handle, indent=2, allow_nan=False)
        handle.write("\n")


if __name__ == "__main__":
    main()
