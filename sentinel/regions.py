"""Optional, local network-prefix lookup for the two sites. No address cache or network I/O."""

import hashlib
import hmac
import ipaddress
import logging
import os
import re
import stat
from pathlib import Path

MAX_BYTES = 8 * 1024 * 1024
MAX_ROWS = 100_000
# Never assign a region more precisely than the site's existing network pseudonym.
MAX_BITS = {4: 24, 6: 48}
NOTICE = "Таблица регионов недоступна или не прошла проверку. Определение региона выключено."


def _read(path):
    location = Path(path)
    if not location.is_absolute() or str(path).startswith(("//", "\\\\")) or location.is_symlink():
        raise ValueError
    if not location.is_file():
        raise ValueError
    flags = os.O_RDONLY
    for option in ("O_BINARY", "O_NOFOLLOW", "O_NONBLOCK"):
        flags |= getattr(os, option, 0)
    with os.fdopen(os.open(location, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_BYTES:
            raise ValueError
        raw = stream.read(MAX_BYTES + 1)
        if len(raw) != info.st_size:
            raise ValueError
    return raw


def _code(value, levels):
    if value in ("", "-"):
        return None  # An explicit gap overrides a less specific network.
    if not re.fullmatch(r"[A-Z]{2}(?:-[A-Z0-9]{1,3})?", value):
        raise ValueError
    country, _, subdivision = value.partition("-")
    if country in ("AA", "XX", "ZZ", "UN") or subdivision in ("UNK", "XX", "XXX", "ZZ", "ZZZ"):
        raise ValueError
    # Changing between country and subdivision for the same country would
    # produce a spurious "new region" under the exact-match risk rule.
    if levels.setdefault(country, bool(subdivision)) != bool(subdivision):
        raise ValueError
    return value


def _parse(raw):
    if raw.count(b"\n") > MAX_ROWS + 1:
        raise ValueError
    lines = raw.replace(b"\r\n", b"\n").decode("ascii").removesuffix("\n").split("\n")
    if not 2 <= len(lines) <= MAX_ROWS + 1 or lines[0] != "cidr,region":
        raise ValueError
    families = {4: {}, 6: {}}
    levels = {}
    for line in lines[1:]:
        if len(line) > 55:
            raise ValueError
        prefix, region = line.split(",")
        if len(prefix) > 48 or "%" in prefix or not re.search(r"/[1-9][0-9]{0,2}$", prefix):
            raise ValueError
        network = ipaddress.ip_network(prefix, strict=True)
        if network.prefixlen > MAX_BITS[network.version]:
            raise ValueError
        shift = network.max_prefixlen - network.prefixlen
        rows = families[network.version].setdefault(shift, {})
        key = int(network.network_address) >> shift
        if key in rows:
            raise ValueError
        rows[key] = _code(region, levels)
    if not levels:
        raise ValueError
    return Table(families, len(lines) - 1)


class Table:
    __slots__ = ("_routes", "count")

    def __init__(self, families, count):
        # A smaller right shift is a longer prefix. Search order is independent
        # of CSV ordering and bounded by 24 or 48 dictionary lookups.
        self._routes = {family: tuple(sorted(index.items())) for family, index in families.items()}
        self.count = count

    def lookup(self, address):
        if isinstance(address, ipaddress.IPv6Address):
            if address.scope_id is not None:
                return None
            address = address.ipv4_mapped or address
        if not isinstance(address, (ipaddress.IPv4Address, ipaddress.IPv6Address)):
            return None
        # ipaddress may cache the arguments of its classification helpers.
        # Only pass a coarse network base, never a visitor’s host address.
        base = ipaddress.ip_network(
            (address, MAX_BITS[address.version]), strict=False
        ).network_address
        if (
            not base.is_global
            or base.is_multicast
            or base.is_reserved
            or base.is_loopback
            or base.is_link_local
        ):
            return None
        value = int(base)
        for shift, rows in self._routes[base.version]:
            key = value >> shift
            if key in rows:
                return rows[key]
        return None


def load(role, path, checksum):
    """Load once at startup. Never expose a path, address, digest or parsing exception."""
    if role not in ("shop", "office") or (not path and not checksum):
        return None
    try:
        if not path or not re.fullmatch("[a-f0-9]{64}", checksum):
            raise ValueError
        raw = _read(path)
        if not hmac.compare_digest(hashlib.sha256(raw).hexdigest(), checksum):
            raise ValueError
        return _parse(raw)
    except OSError, TypeError, ValueError:
        pass
    logging.getLogger(__name__).warning(NOTICE)
    return None
