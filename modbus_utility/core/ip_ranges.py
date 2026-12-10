"""Parse host lists for multi-IP Modbus TCP scans.

Accepted, separated by commas, spaces or new lines:

* ``192.168.1.10``                 single IPv4/IPv6 address or host name
* ``192.168.1.10-20``              last-octet range
* ``192.168.1.10-192.168.1.40``    full range
* ``192.168.1.0/28``               CIDR block (network/broadcast excluded below /31)
"""

from __future__ import annotations

import ipaddress
import re

from ..config.settings import is_valid_host

MAX_HOSTS = 1024


class HostListError(ValueError):
    pass


def parse_hosts(text: str, max_hosts: int = MAX_HOSTS) -> list[str]:
    hosts: list[str] = []
    seen: set[str] = set()
    for token in re.split(r"[\s,;]+", text.strip()):
        if not token:
            continue
        for host in _expand(token):
            if host not in seen:
                seen.add(host)
                hosts.append(host)
            if len(hosts) > max_hosts:
                raise HostListError(f"more than {max_hosts} hosts - narrow the range")
    return hosts


def _expand(token: str) -> list[str]:
    if "/" in token:
        try:
            net = ipaddress.ip_network(token, strict=False)
        except ValueError as exc:
            raise HostListError(f"invalid network '{token}': {exc}") from None
        if net.num_addresses > MAX_HOSTS + 2:
            raise HostListError(f"network '{token}' has too many addresses")
        hosts = list(net.hosts()) if net.prefixlen < net.max_prefixlen - 1 else list(net)
        return [str(h) for h in hosts]
    if "-" in token and re.fullmatch(r"[0-9.]+-[0-9.]+", token):
        first, last = token.split("-", 1)
        try:
            start = ipaddress.IPv4Address(first)
            end = ipaddress.IPv4Address(last) if "." in last else ipaddress.IPv4Address(
                ".".join(first.split(".")[:3] + [last]))
        except ValueError as exc:
            raise HostListError(f"invalid range '{token}': {exc}") from None
        if int(end) < int(start):
            raise HostListError(f"range '{token}' ends before it starts")
        if int(end) - int(start) + 1 > MAX_HOSTS:
            raise HostListError(f"range '{token}' has too many addresses")
        return [str(ipaddress.IPv4Address(i)) for i in range(int(start), int(end) + 1)]
    if not is_valid_host(token):
        raise HostListError(f"'{token}' is not a valid IP address or host name")
    return [token]
