"""Find robots on the LAN by speaking the miIO handshake.

A miIO device answers a 32-byte hello on UDP/54321 with its device id. Modern
firmware returns an all-``ff`` token (it no longer leaks the real one), but the
device id is enough to recognise a robot whose DHCP lease has moved.
"""
from __future__ import annotations

import ipaddress
import socket
import time

HELLO = bytes.fromhex("21310020" + "ff" * 28)
PORT = 54321


def _local_ipv4() -> str | None:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 1))  # TEST-NET-1: routed nowhere, sends nothing
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


def ping(ip: str, timeout: float = 0.6, attempts: int = 3) -> int | None:
    """Return the device id at ``ip``, or None if nothing answers.

    Retries, because this is UDP on a home network — very often with a mesh
    or extender in the path. A single dropped packet must not be read as "the
    robot has moved", or callers escalate to a full subnet scan for nothing.
    """
    for _ in range(attempts):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(timeout)
        try:
            s.sendto(HELLO, (ip, PORT))
            data, _ = s.recvfrom(1024)
        except OSError:
            continue
        finally:
            s.close()
        if len(data) >= 32 and data[:2] == b"\x21\x31":
            return int.from_bytes(data[8:12], "big")
    return None


def scan(subnet: str | None = None, wait: float = 4.0) -> dict[str, int]:
    """Sweep a /24 and return ``{ip: did}`` for everything that answers."""
    if subnet is None:
        local = _local_ipv4()
        if not local:
            return {}
        subnet = str(ipaddress.ip_network(f"{local}/24", strict=False))

    net = ipaddress.ip_network(subnet, strict=False)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    s.settimeout(0.4)

    try:
        s.sendto(HELLO, (str(net.broadcast_address), PORT))
        for host in net.hosts():
            try:
                s.sendto(HELLO, (str(host), PORT))
            except OSError:
                pass  # unreachable host mid-sweep is expected

        found: dict[str, int] = {}
        deadline = time.time() + wait
        while time.time() < deadline:
            try:
                data, addr = s.recvfrom(1024)
            except socket.timeout:
                continue
            if len(data) >= 32 and data[:2] == b"\x21\x31":
                found[addr[0]] = int.from_bytes(data[8:12], "big")
        return found
    finally:
        s.close()


def locate(did: str | int, subnet: str | None = None) -> str | None:
    """Find the current address of a known robot."""
    target = int(did)
    for ip, found in scan(subnet).items():
        if found == target:
            return ip
    return None
