"""Unit tests for nms_alarm_query.nms_log.parser (no DB, no network)."""

import sys
import os
import tempfile
import textwrap
import unittest
from datetime import datetime
from pathlib import Path

# Ensure the package is importable without a full `pip install -e .`
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from nms_alarm_query.nms_log.parser import (
    _derive_steps,
    _file_hour_dt,
    _fmt_ts,
    _parse_dt,
    _parse_line,
    resolve_file_globs,
    scan_log_trace,
)


class TestParseLineValid(unittest.TestCase):
    def test_15char_component(self):
        line = "[2026-04-01 14:30:21.047] [I][EventChecker  ][00123] EventID[18] User Check OK"
        result = _parse_line(line)
        self.assertIsNotNone(result)
        self.assertEqual(result["ts"], "2026-04-01 14:30:21.047")
        self.assertEqual(result["level"], "I")
        self.assertEqual(result["component"], "EventChecker")
        self.assertEqual(result["line_no"], "00123")
        self.assertEqual(result["event_id"], "18")
        self.assertIn("EventID[18]", result["body"])

    def test_30char_component(self):
        line = "[2026-04-01 14:30:24.013] [W][DataManager::addSendData    ][00456] EventID[18] Add Send Data Mng Map"
        result = _parse_line(line)
        self.assertIsNotNone(result)
        self.assertEqual(result["event_id"], "18")
        self.assertEqual(result["level"], "W")

    def test_no_event_id(self):
        line = "[2026-04-01 14:30:20.000] [I][ThreadPool     ][00001] Worker thread started"
        result = _parse_line(line)
        self.assertIsNotNone(result)
        self.assertIsNone(result["event_id"])

    def test_error_level(self):
        line = "[2026-04-01 14:30:25.999] [E][DBConnector    ][00789] EventID[99] DB connection failed"
        result = _parse_line(line)
        self.assertIsNotNone(result)
        self.assertEqual(result["level"], "E")
        self.assertEqual(result["event_id"], "99")

    def test_invalid_header(self):
        self.assertIsNone(_parse_line("not a log line at all"))
        self.assertIsNone(_parse_line(""))
        self.assertIsNone(_parse_line("[2026-04-01] INFO something happened"))


class TestFileHourDt(unittest.TestCase):
    def test_standard_noti_filename(self):
        dt = _file_hour_dt("2026-04-01-NC_NOTI[14].log")
        self.assertIsNotNone(dt)
        self.assertEqual(dt, datetime(2026, 4, 1, 14))

    def test_padded_hour(self):
        dt = _file_hour_dt("2026-04-01-NC_NOTI[09].log")
        self.assertIsNotNone(dt)
        self.assertEqual(dt.hour, 9)

    def test_no_date_in_name(self):
        self.assertIsNone(_file_hour_dt("somelog.log"))
        self.assertIsNone(_file_hour_dt("archive.tar.gz"))

    def test_inside_path(self):
        dt = _file_hour_dt("/var/log/nms/2026-03-31-NC_NOTI_DUMP[23].log")
        self.assertIsNotNone(dt)
        self.assertEqual(dt, datetime(2026, 3, 31, 23))


class TestParseDt(unittest.TestCase):
    def test_with_ms(self):
        dt = _parse_dt("2026-04-01 14:30:21.047")
        self.assertIsNotNone(dt)
        self.assertEqual(dt.microsecond, 47000)

    def test_without_ms(self):
        dt = _parse_dt("2026-04-01 14:30:21")
        self.assertIsNotNone(dt)
        self.assertEqual(dt.second, 21)

    def test_iso_format(self):
        dt = _parse_dt("2026-04-01T14:30:21.047000")
        self.assertIsNotNone(dt)

    def test_invalid(self):
        self.assertIsNone(_parse_dt("not-a-date"))


class TestResolveFileGlobs(unittest.TestCase):
    def setUp(self):
        self._prev_globs = os.environ.pop("NMS_LOG_FILE_GLOBS", None)

    def tearDown(self):
        if self._prev_globs is not None:
            os.environ["NMS_LOG_FILE_GLOBS"] = self._prev_globs
        else:
            os.environ.pop("NMS_LOG_FILE_GLOBS", None)

    def test_explicit_wins(self):
        self.assertEqual(resolve_file_globs(["*A*.log", "*B*.log"]), ["*A*.log", "*B*.log"])

    def test_empty_explicit_uses_default(self):
        self.assertEqual(resolve_file_globs([]), ["*NC_NOTI*.log"])
        self.assertEqual(resolve_file_globs(None), ["*NC_NOTI*.log"])

    def test_env_var_comma_separated(self):
        os.environ["NMS_LOG_FILE_GLOBS"] = " *NC_X*.log , *NC_Y*.log "
        self.assertEqual(resolve_file_globs(None), ["*NC_X*.log", "*NC_Y*.log"])


class TestFmtTs(unittest.TestCase):
    def test_millisecond_output(self):
        dt = datetime(2026, 4, 1, 14, 30, 21, 47000)
        self.assertEqual(_fmt_ts(dt), "2026-04-01 14:30:21.047")

    def test_zero_ms(self):
        dt = datetime(2026, 4, 1, 0, 0, 0, 0)
        self.assertEqual(_fmt_ts(dt), "2026-04-01 00:00:00.000")


class TestDeriveSteps(unittest.TestCase):
    def _make_line(self, ts: str, component: str, body: str) -> dict:
        return {
            "ts": ts,
            "level": "I",
            "component": component,
            "line_no": "00001",
            "body": body,
            "event_id": "18",
        }

    def test_single_step_no_delta(self):
        lines = [self._make_line("2026-04-01 14:30:21.047", "EventChecker", "User Check")]
        steps = _derive_steps(lines)
        self.assertEqual(len(steps), 1)
        self.assertIsNone(steps[0]["delta_ms"])
        self.assertEqual(steps[0]["order"], 1)

    def test_delta_ms_computed(self):
        lines = [
            self._make_line("2026-04-01 14:30:21.047", "EventChecker", "User Check"),
            self._make_line("2026-04-01 14:30:24.013", "DataManager", "Add Send Data"),
        ]
        steps = _derive_steps(lines)
        self.assertEqual(len(steps), 2)
        self.assertIsNone(steps[0]["delta_ms"])
        self.assertEqual(steps[1]["delta_ms"], 2966)

    def test_summary_truncated_at_120(self):
        long_body = "X" * 200
        lines = [self._make_line("2026-04-01 14:30:21.000", "Comp", long_body)]
        steps = _derive_steps(lines)
        self.assertEqual(len(steps[0]["summary"]), 120)


class TestScanLogTrace(unittest.TestCase):
    """Integration-style tests using a temporary directory with real files."""

    _SAMPLE_LINES = textwrap.dedent("""\
        [2026-04-01 14:30:21.047] [I][EventChecker  ][00123] EventID[18] User Check OK
        [2026-04-01 14:30:21.100] [I][SomeOther     ][00050] Thread heartbeat (no EventID)
        [2026-04-01 14:30:24.013] [W][DataManager   ][00456] EventID[18] Add Send Data Mng Map
        [2026-04-01 14:30:33.000] [I][Notifier      ][00999] EventID[18] SMS sent OK UserID[42]
        [2026-04-01 14:30:34.046] [I][EventChecker  ][00123] EventID[99] Unrelated event
    """)

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        log_path = Path(self.tmpdir.name) / "2026-04-01-NC_NOTI[14].log"
        log_path.write_text(self._SAMPLE_LINES, encoding="utf-8")
        self.log_root = self.tmpdir.name

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_finds_matching_lines(self):
        ws = datetime(2026, 4, 1, 14, 30, 0)
        we = datetime(2026, 4, 1, 14, 31, 0)
        result = scan_log_trace("18", ws, we, log_root=self.log_root)
        self.assertTrue(result["ok"])
        self.assertIsNone(result["error_code"])
        self.assertEqual(len(result["steps"]), 3)

    def test_step_order_and_delta(self):
        ws = datetime(2026, 4, 1, 14, 30, 0)
        we = datetime(2026, 4, 1, 14, 31, 0)
        result = scan_log_trace("18", ws, we, log_root=self.log_root)
        steps = result["steps"]
        self.assertEqual(steps[0]["order"], 1)
        self.assertIsNone(steps[0]["delta_ms"])
        self.assertEqual(steps[1]["delta_ms"], 2966)  # 24.013 - 21.047 = 2966 ms

    def test_total_span_ms(self):
        ws = datetime(2026, 4, 1, 14, 30, 0)
        we = datetime(2026, 4, 1, 14, 31, 0)
        result = scan_log_trace("18", ws, we, log_root=self.log_root)
        # 14:30:33.000 - 14:30:21.047 = 11953 ms
        self.assertEqual(result["total_span_ms"], 11953)

    def test_filters_by_event_id(self):
        ws = datetime(2026, 4, 1, 14, 30, 0)
        we = datetime(2026, 4, 1, 14, 31, 0)
        result = scan_log_trace("99", ws, we, log_root=self.log_root)
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["steps"]), 1)
        self.assertIn("Unrelated event", result["steps"][0]["summary"])

    def test_no_file_for_window(self):
        ws = datetime(2026, 4, 2, 10, 0, 0)
        we = datetime(2026, 4, 2, 11, 0, 0)
        result = scan_log_trace("18", ws, we, log_root=self.log_root)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "LOG_NOT_FOUND")

    def test_no_matching_event_id(self):
        ws = datetime(2026, 4, 1, 14, 30, 0)
        we = datetime(2026, 4, 1, 14, 31, 0)
        result = scan_log_trace("999", ws, we, log_root=self.log_root)
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["steps"]), 0)
        self.assertTrue(any("찾지 못했습니다" in c for c in result["caveats"]))

    def test_log_root_not_configured(self):
        result = scan_log_trace("18", datetime(2026, 4, 1, 14, 0), datetime(2026, 4, 1, 15, 0), log_root=None)
        # Only fails if NMS_LOG_ROOT is also not set in the environment.
        if not os.environ.get("NMS_LOG_ROOT"):
            self.assertFalse(result["ok"])
            self.assertEqual(result["error_code"], "LOG_ROOT_NOT_CONFIGURED")

    def test_source_files_recorded(self):
        ws = datetime(2026, 4, 1, 14, 30, 0)
        we = datetime(2026, 4, 1, 14, 31, 0)
        result = scan_log_trace("18", ws, we, log_root=self.log_root)
        self.assertIn("2026-04-01-NC_NOTI[14].log", result["source_files"])

    def test_schema_version(self):
        ws = datetime(2026, 4, 1, 14, 30, 0)
        we = datetime(2026, 4, 1, 14, 31, 0)
        result = scan_log_trace("18", ws, we, log_root=self.log_root)
        self.assertEqual(result["schema_version"], "1.0")

    def test_max_lines_limit(self):
        ws = datetime(2026, 4, 1, 14, 30, 0)
        we = datetime(2026, 4, 1, 14, 31, 0)
        # max_lines=1 stops reading after first line; EventID[18] is on line 1, so 1 result.
        result = scan_log_trace("18", ws, we, log_root=self.log_root, max_lines=1)
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["steps"]), 1)

    def test_custom_glob_systrap_filename(self):
        """NC_SYSTRAP-style name is found only when glob includes it."""
        ws = datetime(2026, 4, 1, 14, 30, 0)
        we = datetime(2026, 4, 1, 14, 31, 0)
        trap = Path(self.log_root) / "2026-04-01-NC_SYSTRAP[14].log"
        trap.write_text(self._SAMPLE_LINES, encoding="utf-8")
        r_default = scan_log_trace("18", ws, we, log_root=self.log_root)
        self.assertTrue(r_default["ok"])
        self.assertEqual(len(r_default["steps"]), 3)
        r_both = scan_log_trace(
            "18",
            ws,
            we,
            log_root=self.log_root,
            file_globs=["*NC_NOTI*.log", "*NC_SYSTRAP*.log"],
        )
        self.assertTrue(r_both["ok"])
        self.assertEqual(len(r_both["steps"]), 6)
        names = " ".join(r_both["source_files"])
        self.assertIn("NC_SYSTRAP", names)
        self.assertIn("NC_NOTI", names)


if __name__ == "__main__":
    unittest.main()
