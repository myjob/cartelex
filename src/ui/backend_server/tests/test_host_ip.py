"""Tests for the host LAN address lookup used at container start."""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from ui.backend_server.host_ip import find_host_ip, main

_HEADER = "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\tMTU\tWindow\tIRTT\n"
_DEFAULT = "enp6s0\t00000000\t0101A8C0\t0003\t0\t0\t100\t00000000\t0\t0\t0\n"
_DOCKER = "docker0\t000011AC\t00000000\t0001\t0\t0\t0\t0000FFFF\t0\t0\t0\n"
_LAN = "enp6s0\t0001A8C0\t00000000\t0001\t0\t0\t100\t00FFFFFF\t0\t0\t0\n"
_WIFI_DEFAULT = "wlan0\t00000000\t0100000A\t0003\t0\t0\t600\t00000000\t0\t0\t0\n"
_WIFI = "wlan0\t0000000A\t00000000\t0001\t0\t0\t600\t00FFFFFF\t0\t0\t0\n"


def _trie(*addresses: str) -> str:
    """Render local addresses the way /proc/net/fib_trie lists them."""
    lines = ["Main:", "  +-- 0.0.0.0/0 3 0 5", "     |-- localhost", "        /24 link UNICAST"]
    for address in addresses:
        lines += [f"     |-- {address}", "        /32 host LOCAL"]
    return "\n".join(lines) + "\n"


class FindHostIpTest(unittest.TestCase):
    """The address on the default route's network wins over Docker bridges."""

    def test_picks_lan_address_not_docker_bridge(self) -> None:
        trie = _trie("127.0.0.1", "172.17.0.1", "localhost")
        self.assertEqual(find_host_ip(_HEADER + _DEFAULT + _DOCKER + _LAN, trie), "localhost")

    def test_lowest_metric_default_route_wins(self) -> None:
        routes = _HEADER + _WIFI_DEFAULT + _DEFAULT + _WIFI + _LAN
        self.assertEqual(find_host_ip(routes, _trie("10.0.0.7", "localhost")), "localhost")

    def test_no_default_route_gives_none(self) -> None:
        self.assertIsNone(find_host_ip(_HEADER + _DOCKER, _trie("172.17.0.1")))

    def test_no_address_on_the_network_gives_none(self) -> None:
        self.assertIsNone(find_host_ip(_HEADER + _DEFAULT + _LAN, _trie("172.17.0.1")))


class MainTest(unittest.TestCase):
    """The command reports failure by exit code and prints only the address."""

    def _run(self, folder: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = main([folder])
        return code, out.getvalue()

    def test_missing_files_print_nothing_and_fail(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(self._run(folder), (1, ""))

    def test_reads_both_files(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "route").write_text(_HEADER + _DEFAULT + _LAN)
            Path(folder, "fib_trie").write_text(_trie("localhost"))
            self.assertEqual(self._run(folder), (0, "localhost"))


if __name__ == "__main__":
    unittest.main()
