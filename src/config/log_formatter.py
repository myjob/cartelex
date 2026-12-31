"""Formatter for log files that are read with line tools such as ``grep``."""

import logging
import re

_ANSI = re.compile(r"\x1b\[[0-9;]*m")


class LinePrefixFormatter(logging.Formatter):
    """Repeat the prefix on every line and drop terminal colour codes.

    The standard formatter prefixes a message once, so the later lines of a
    banner, table or traceback carry no time, level or logger name.
    """

    def format(self, record: logging.LogRecord) -> str:
        """Format a record so that each of its lines stands on its own.

        Args:
            record: The record to format; its message is not changed.

        Returns:
            The formatted text, every line starting with time, level and logger name.
        """
        head, *rest = _ANSI.sub("", super().format(record)).split("\n")
        prefix = f"{self.formatTime(record, self.datefmt)} - {record.levelname} - {record.name} - "
        return "\n".join([head, *(prefix + line for line in rest)])
