"""Offline checks for the fixed V13 TSLA archive and its day-level input hashes."""

import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from lane_z import tsla_v10_days, tsla_v11_days, tsla_v13_days as archive
from lane_z.tsla_cadence import window_bounds
from lane_z.tsla_depth_data import AggressiveTrade


DAY = "2026-04-20"


def evidence(day):
    return {"files": [{"file": p.as_posix(), "sha256": f"{i:064x}"}
                      for i, (_, _, p) in enumerate(archive._hourly_files(day))],
            "aws": {"sha256": "f" * 64}}


class ArchiveTests(unittest.TestCase):
    def test_calendar_and_file_coverage(self):
        self.assertEqual(archive.WEEKS, (tuple(f"2026-04-{d}" for d in range(20, 25)),
                                         tuple(f"2026-05-0{d}" for d in range(4, 9))))
        self.assertEqual(archive.DAYS, sum(archive.WEEKS, ()))
        self.assertEqual(set(archive.INPUT_SHA256), set(archive.DAYS))
        self.assertEqual([date.fromisoformat(d).weekday() for d in archive.DAYS], list(range(5)) * 2)
        self.assertFalse(set(archive.DAYS) & set(tsla_v10_days.DAYS + tsla_v11_days.DAYS))
        for day in archive.DAYS:
            self.assertEqual([p.as_posix() for _, _, p in archive._hourly_files(day)],
                             [f"hyperliquid_futures/{day}/{h}/xyz:TSLA_{k}.parquet"
                              for h in range(13, 20) for k in ("orderbook", "trades")])
        for day in ("2026-04-25", "2026-05-01", "2026-05-11"):
            with self.assertRaises(ValueError):
                archive.load_day(Path("unused"), day)

    def test_loader_verifies_digest_and_keeps_regular_session_coverage(self):
        start = window_bounds(DAY, "regular")[1]
        tape = [AggressiveTrade(start, start + 310_000, 1, 200, 1)]
        source = evidence(DAY)
        digest = archive._digest(DAY, source)
        with patch.object(archive, "_load_archive", return_value=({}, [], tape, [], source)) as read:
            with self.assertRaisesRegex(ValueError, "changed"):
                archive.load_day(Path("test"), DAY)
            with patch.dict(archive.INPUT_SHA256, {DAY: digest}):
                *_, audit = archive.load_day(Path("test"), DAY)
                self.assertEqual(read.call_args.args[0], Path("test/tsla-next/v13/days"))
                self.assertEqual(audit["input_sha256"], digest)
                self.assertEqual(audit["regular_trades"]["median_receipt_delay_ms"], 310)
                source["aws"]["sha256"] = "0" * 64
                with self.assertRaisesRegex(ValueError, "changed"):
                    archive.load_day(Path("test"), DAY)

    def test_manifest_rejects_replaced_missing_duplicate_or_misdated_hours(self):
        source = evidence(DAY)
        digest = archive._digest(DAY, source)
        files = source["files"]
        files.reverse()
        self.assertEqual(archive._digest(DAY, source), digest)
        files[0]["sha256"] = "b" * 64
        self.assertNotEqual(archive._digest(DAY, source), digest)
        for incomplete in (files[1:], files + files[:1], evidence("2026-05-04")["files"]):
            with self.assertRaisesRegex(ValueError, "market files"):
                archive._digest(DAY, {**source, "files": incomplete})

    def test_cli_download_is_opt_in(self):
        with patch.object(archive, "_download_archive") as download, patch.object(
            archive, "load_day", return_value=({}, [], [], [], {})
        ) as load, patch("builtins.print"):
            with patch("sys.argv", ["audit"]):
                archive.main()
            download.assert_not_called()
            self.assertEqual([c.args[1] for c in load.call_args_list], list(archive.DAYS))
            with patch("sys.argv", ["audit", "--root", "test", "--download"]):
                archive.main()
            download.assert_called_once_with(Path("test") / archive.DIRECTORY, archive.DAYS)
