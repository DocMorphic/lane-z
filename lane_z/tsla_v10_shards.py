"""Read only consecutive heights and UTC times from public Hyperliquid explorer shards."""

import hashlib
import io
import re
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import urlopen


BASE = "https://aws-public-blockchain.s3.amazonaws.com/v1.1/hyperliquid/mainnet/explorer_blocks"
MAX_BYTES = 64 * 1024 * 1024
UTC_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,9})?")


def _url(last):
    if type(last) is not int or last <= 0 or last % 100:
        raise ValueError("the last shard height must be a positive multiple of 100")
    # Directory intervals are open at the left and closed at the right.
    high = (last - 1) // 100_000_000 * 100_000_000
    low = (last - 1) // 100_000 * 100_000
    return f"{BASE}/{high}/{low}/{last}.rmp.lz4"


def _fetch(url):
    for attempt in range(4):
        try:
            with urlopen(url, timeout=40) as response:
                raw = response.read(MAX_BYTES + 1)
                if (response.status != 200 or not 0 < len(raw) <= MAX_BYTES
                        or len(raw) != int(response.headers.get("Content-Length", -1))):
                    raise ValueError("incomplete or oversized explorer shard")
                return raw
        except (URLError, TimeoutError, ConnectionError) as error:
            if attempt == 3 or isinstance(error, HTTPError) and error.code not in (429, 500, 502, 503, 504):
                raise
            time.sleep(2 ** attempt)


def _times(data, last):
    import msgpack

    stream = msgpack.Unpacker(io.BytesIO(data))
    times = []
    try:
        if stream.read_array_header() != 100:
            raise ValueError("expected 100 explorer blocks")
        for height in range(last - 99, last + 1):
            header = None
            for _ in range(stream.read_map_header()):
                if stream.unpack() != "header":
                    stream.skip()  # Do not deserialize transactions or include them in the audit.
                    continue
                if header is not None:
                    raise ValueError("duplicate block header")
                header = stream.unpack()
            if (not isinstance(header, dict) or type(header.get("height")) is not int
                    or header["height"] != height):
                raise ValueError("wrong or missing explorer height")
            stamp = header.get("block_time")
            if not isinstance(stamp, str) or not UTC_TIME.fullmatch(stamp):
                raise ValueError("invalid UTC block time")
            # Header times are UTC. Integer division avoids rounding into the next millisecond.
            elapsed = datetime.fromisoformat(stamp) - datetime(1970, 1, 1)
            us = (elapsed // timedelta(milliseconds=1)) * 1_000
            if us <= 0 or times and us <= times[-1]:
                raise ValueError("expected increasing block times")
            times.append(us)
    except msgpack.OutOfData as exc:
        raise ValueError("truncated explorer shard") from exc
    if stream.tell() != len(data):
        raise ValueError("trailing explorer data")
    return times


def shard(root: Path, last: int, *, download=False):
    """Return a 100-block clock in microseconds plus a compact public audit."""
    url = _url(last)
    path = root / "tsla-next/v10/shards" / f"{last}.rmp.lz4"
    fetch = download and not path.exists()
    raw = _fetch(url) if fetch else path.read_bytes()
    if not 0 < len(raw) <= MAX_BYTES:
        raise ValueError("empty or oversized explorer shard")
    decoded = subprocess.run(["lz4", "-dc"], input=raw, stdout=subprocess.PIPE, check=True)
    times = _times(decoded.stdout, last)
    if fetch:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as file:
            file.write(raw)
    return times, {"file": path.name, "url": url, "sha256": hashlib.sha256(raw).hexdigest(),
                   "first_height": last - 99, "last_height": last}
