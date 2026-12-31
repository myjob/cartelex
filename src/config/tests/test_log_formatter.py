"""Tests for the per-line log file formatter."""

import logging
import logging.config
import sys
import unittest
from pathlib import Path

import yaml

from config.log_formatter import LinePrefixFormatter

_FORMAT = "%(asctime)s - %(levelname)s - %(name)s - %(message)s"
_CONFIG = Path(__file__).resolve().parents[3] / "config_main" / "logging_config.yaml"


def _record(message: str, *args: object, exc_info: object = None) -> logging.LogRecord:
    """Build a critical record."""
    return logging.LogRecord("config.gate", logging.CRITICAL, __file__, 1, message, args, exc_info)


class TestLinePrefixFormatter(unittest.TestCase):
    def setUp(self) -> None:
        self.formatter = LinePrefixFormatter(_FORMAT)

    def test_every_line_of_a_banner_has_the_same_prefix(self) -> None:
        lines = self.formatter.format(_record("\033[1m====\nTRIPPED (cooldown %d/5)\n====\033[0m", 1)).split("\n")
        prefix = lines[0].removesuffix("====")
        self.assertRegex(prefix, r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3} - CRITICAL - config\.gate - $")
        self.assertEqual(lines, [prefix + "====", prefix + "TRIPPED (cooldown 1/5)", prefix + "===="])

    def test_single_line_equals_the_standard_format(self) -> None:
        record = _record("plain")
        self.assertEqual(self.formatter.format(record), logging.Formatter(_FORMAT).format(record))

    def test_traceback_lines_are_prefixed(self) -> None:
        try:
            raise ValueError("boom")
        except ValueError:
            output = self.formatter.format(_record("failed", exc_info=sys.exc_info()))
        self.assertIn("ValueError: boom", output)
        self.assertTrue(all(" - CRITICAL - config.gate - " in line for line in output.split("\n")))

    def test_record_is_left_unchanged_for_other_handlers(self) -> None:
        record = _record("\033[1mbold\nnext\033[0m")
        self.formatter.format(record)
        self.assertEqual(logging.Formatter("%(message)s").format(record), "\033[1mbold\nnext\033[0m")


class TestLoggingConfig(unittest.TestCase):
    def test_file_uses_the_formatter_and_console_does_not(self) -> None:
        config = yaml.safe_load(_CONFIG.read_text(encoding="utf-8"))
        spec = config["formatters"][config["handlers"]["file"]["formatter"]]
        self.assertIsInstance(logging.config.DictConfigurator({}).configure_formatter(dict(spec)), LinePrefixFormatter)
        self.assertEqual(config["handlers"]["console"]["formatter"], "simple")


if __name__ == "__main__":
    unittest.main()
