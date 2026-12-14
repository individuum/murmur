"""Local-only guard: refuse to send audio anywhere but this office.

With `local_only` on, Murmur resolves the configured server name and connects
only if *every* address it resolves to is on this machine or in a private
network range (10/8, 172.16/12, 192.168/16, link-local, IPv6 ULA). A typo, a
changed DNS record or a copied config that points at a public host then
produces an error instead of an upload.

This guards against misconfiguration. It is not a firewall: it cannot stop
other software on the PC, and a VPN that maps private addresses to another
site still counts as private.
"""
from __future__ import annotations

import ipaddress
import socket
import time
from typing import Callable, Iterable, Optional

Resolver = Callable[[str], Iterable[str]]

_CACHE_SECONDS = 60.0
_cache: dict[str, tuple[float, Optional[str]]] = {}


class NotLocalError(RuntimeError):
    """The server is not on the local network and local-only mode is on."""


def _system_resolver(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    return [info[4][0] for info in infos]


def is_private_address(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.is_unspecified or ip.is_multicast:
        return False
    # CGNAT space (100.64/10) is "not global" but belongs to the provider.
    if ip.version == 4 and ip in ipaddress.ip_network("100.64.0.0/10"):
        return False
    return ip.is_loopback or ip.is_private or ip.is_link_local


def why_not_local(host: str, resolver: Optional[Resolver] = None) -> Optional[str]:
    """None if `host` is local; otherwise a one-line reason."""
    host = (host or "").strip().strip("[]")
    if not host:
        return "no server name configured"
    try:
        addresses = list((resolver or _system_resolver)(host))
    except OSError as exc:
        return f"{host} cannot be resolved ({exc})"
    if not addresses:
        return f"{host} cannot be resolved"
    public = sorted({a for a in addresses if not is_private_address(a)})
    if public:
        return f"{host} resolves to {public[0]}, which is outside the local network"
    return None


def check(host: str, resolver: Optional[Resolver] = None) -> None:
    """Raise NotLocalError unless `host` is on the local network.

    Results are cached for a minute so a dictation does not wait on DNS, but
    short enough that a changed record is noticed.
    """
    now = time.monotonic()
    cached = _cache.get(host) if resolver is None else None
    if cached and now - cached[0] < _CACHE_SECONDS:
        reason = cached[1]
    else:
        reason = why_not_local(host, resolver)
        if resolver is None:
            _cache[host] = (now, reason)
    if reason:
        raise NotLocalError(f"Local-only mode: {reason}. Nothing was sent.")


def clear_cache() -> None:
    _cache.clear()
