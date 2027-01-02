"""Print the Docker host's LAN address, for the links the chat UI shows.

A container on a bridge network only knows Docker's internal addresses.
docker-compose.yml therefore mounts the host's ``/proc/1/net/route`` and
``/proc/1/net/fib_trie`` read-only and runs this file at every container start.
Standard library only: it runs before the application is loaded.
"""

import ipaddress
import re
import sys
from pathlib import Path

_LOCAL_ADDRESS = re.compile(r"\|-- (\S+)\n\s+/32 host LOCAL")
_ANY = "00000000"


def _decode(value: str) -> str:
    """Convert an address from ``/proc/net/route`` to dotted notation.

    Args:
        value: Eight hex digits in little-endian byte order.

    Returns:
        The dotted IPv4 notation.
    """
    return str(ipaddress.IPv4Address(bytes.fromhex(value)[::-1]))


def find_host_ip(route: str, fib_trie: str) -> str | None:
    """Find the host's own address on the network of its default route.

    Args:
        route: Content of the host's ``/proc/net/route``.
        fib_trie: Content of the host's ``/proc/net/fib_trie``.

    Returns:
        The IPv4 address, or None without a default route or a matching address.
    """
    rows = [line.split() for line in route.splitlines()[1:] if line.strip()]
    defaults = [row for row in rows if row[1] == _ANY and row[7] == _ANY]
    if not defaults:
        return None
    interface = min(defaults, key=lambda row: int(row[6]))[0]
    networks = [
        ipaddress.IPv4Network(f"{_decode(row[1])}/{_decode(row[7])}")
        for row in rows
        if row[0] == interface and row[1] != _ANY
    ]
    for address in _LOCAL_ADDRESS.findall(fib_trie):
        if any(ipaddress.IPv4Address(address) in network for network in networks):
            return address
    return None


def main(argv: list[str]) -> int:
    """Write the host address to stdout.

    Args:
        argv: The folder holding ``route`` and ``fib_trie``.

    Returns:
        0 when an address was written, 1 when none could be determined.
    """
    folder = Path(argv[0])
    try:
        address = find_host_ip(
            (folder / "route").read_text(), (folder / "fib_trie").read_text()
        )
    except OSError as error:
        sys.stderr.write(f"host_ip: {error}\n")
        return 1
    if address is None:
        sys.stderr.write("host_ip: no address found on the default route's network\n")
        return 1
    sys.stdout.write(address)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
