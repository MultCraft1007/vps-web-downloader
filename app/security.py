"""URL validation and first-line SSRF protection.

This module deliberately performs no HTTP requests.  It validates the URL and
checks every address returned by DNS before a caller hands the URL to a network
client.  Keeping this boundary isolated makes redirect and DNS-pinning controls
possible in a later download layer.
"""

from __future__ import annotations

import ipaddress
import re
import socket
from collections.abc import Callable, Iterable
from typing import Protocol
from urllib.parse import urlsplit, urlunsplit

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
Resolver = Callable[[str], Iterable[str | IPAddress]]
InternetSocketAddress = tuple[str, int] | tuple[str, int, int, int]
RawSocketAddress = InternetSocketAddress | tuple[int, bytes]
EnumGetAddrInfoRecord = tuple[socket.AddressFamily, socket.SocketKind, int, str, RawSocketAddress]
IntGetAddrInfoRecord = tuple[int, int, int, str, InternetSocketAddress]
GetAddrInfoRecord = EnumGetAddrInfoRecord | IntGetAddrInfoRecord
GetAddrInfoResult = list[EnumGetAddrInfoRecord] | list[IntGetAddrInfoRecord]


class GetAddrInfoDelegate(Protocol):
    """Structural type for a socket-compatible address resolver."""

    def __call__(
        self,
        host: str | bytes | None,
        port: str | bytes | int | None,
        family: int = 0,
        type: int = 0,
        proto: int = 0,
        flags: int = 0,
        /,
    ) -> GetAddrInfoResult: ...


_CONTROL_OR_SPACE = re.compile(r"[\x00-\x20\x7f]")
_ALLOWED_SCHEMES = frozenset({"http", "https"})


class URLSecurityError(ValueError):
    """Base class for sanitized URL-security failures."""


class InvalidURLError(URLSecurityError):
    """The supplied value is not a processable HTTP(S) URL."""


class BlockedDestinationError(URLSecurityError):
    """The URL resolves to a destination that must not be contacted."""


class DestinationResolutionError(InvalidURLError):
    """The URL hostname could not be resolved safely."""


def resolve_hostname(hostname: str) -> tuple[str, ...]:
    """Resolve *hostname* to all unique stream-capable IP addresses."""

    try:
        records = socket.getaddrinfo(
            hostname,
            None,
            family=socket.AF_UNSPEC,
            type=socket.SOCK_STREAM,
        )
    except (socket.gaierror, OSError) as exc:
        raise DestinationResolutionError("Não foi possível resolver o destino.") from exc

    addresses_set: set[str] = set()
    for record in records:
        candidate = record[4][0]
        if not isinstance(candidate, str):
            raise DestinationResolutionError("O resolvedor retornou um destino inválido.")
        try:
            ipaddress.ip_address(candidate)
        except ValueError as exc:
            raise DestinationResolutionError("O resolvedor retornou um destino inválido.") from exc
        addresses_set.add(candidate)

    addresses = tuple(sorted(addresses_set))
    if not addresses:
        raise DestinationResolutionError("Não foi possível resolver o destino.")
    return addresses


def guarded_getaddrinfo(
    host: str | bytes | None,
    port: str | bytes | int | None,
    family: int = 0,
    type: int = 0,
    proto: int = 0,
    flags: int = 0,
    *,
    delegate: GetAddrInfoDelegate | None = None,
) -> GetAddrInfoResult:
    """Resolve once, approve every result, and return those exact records.

    A transport can use this as its ``getaddrinfo`` callable and inject its real
    resolver as ``delegate``.  The connection therefore consumes the records
    checked in this call.  A later connection (including one caused by a
    redirect) invokes the guard again and cannot reuse an earlier approval.
    """

    if host is None:
        raise DestinationResolutionError("Não foi possível resolver o destino.")
    if isinstance(host, bytes):
        try:
            text_host = host.decode("ascii")
        except UnicodeDecodeError as exc:
            raise DestinationResolutionError("O hostname do destino é inválido.") from exc
    else:
        text_host = host

    policy_host = _canonical_hostname(text_host)
    try:
        literal = ipaddress.ip_address(policy_host)
    except ValueError:
        pass
    else:
        if _is_blocked_ip(literal):
            raise BlockedDestinationError("O destino informado não é permitido.")

    actual_delegate = socket.getaddrinfo if delegate is None else delegate
    try:
        records = actual_delegate(host, port, family, type, proto, flags)
    except (OSError, ValueError) as exc:
        raise DestinationResolutionError("Não foi possível resolver o destino.") from exc

    if not records:
        raise DestinationResolutionError("Não foi possível resolver o destino.")

    addresses: list[IPAddress] = []
    for record in records:
        try:
            candidate = record[4][0]
        except (IndexError, TypeError) as exc:
            raise DestinationResolutionError("O resolvedor retornou um destino inválido.") from exc
        if not isinstance(candidate, str):
            raise DestinationResolutionError("O resolvedor retornou um destino inválido.")
        addresses.append(_parse_ip(candidate))

    if any(_is_blocked_ip(address) for address in addresses):
        raise BlockedDestinationError("O destino informado não é permitido.")
    return records


def _parse_ip(value: str | IPAddress) -> IPAddress:
    try:
        if isinstance(value, (ipaddress.IPv4Address, ipaddress.IPv6Address)):
            return value
        return ipaddress.ip_address(value)
    except ValueError as exc:
        raise DestinationResolutionError("O resolvedor retornou um destino inválido.") from exc


def _is_blocked_ip(address: IPAddress) -> bool:
    # IPv4-mapped IPv6 addresses must inherit the IPv4 classification.  Without
    # this check, ::ffff:127.0.0.1 could bypass an IPv4-only policy.
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None and _is_blocked_ip(address.ipv4_mapped):
            return True
        if address.sixtofour is not None and _is_blocked_ip(address.sixtofour):
            return True
        if address.teredo is not None:
            server, client = address.teredo
            if _is_blocked_ip(server) or _is_blocked_ip(client):
                return True

    # is_global excludes private, loopback, link-local, unspecified, shared,
    # documentation and most reserved ranges.  The explicit flags cover special
    # cases (notably multicast) whose is_global behavior varies by IP family.
    return (
        not address.is_global
        or address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_unspecified
        or address.is_reserved
        or address.is_multicast
    )


def _canonical_hostname(hostname: str) -> str:
    hostname = hostname.rstrip(".").casefold()
    if not hostname:
        raise InvalidURLError("A URL deve conter um hostname válido.")
    if hostname == "localhost" or hostname.endswith(".localhost"):
        raise BlockedDestinationError("O destino informado não é permitido.")
    if "%" in hostname:
        # Scoped IPv6 literals are meaningful only on a local interface.
        raise BlockedDestinationError("O destino informado não é permitido.")
    try:
        return hostname.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise InvalidURLError("A URL deve conter um hostname válido.") from exc


def _validate_addresses(hostname: str, resolver: Resolver) -> None:
    try:
        literal = ipaddress.ip_address(hostname)
    except ValueError:
        try:
            resolved = tuple(resolver(hostname))
        except DestinationResolutionError:
            raise
        except (socket.gaierror, OSError) as exc:
            raise DestinationResolutionError("Não foi possível resolver o destino.") from exc
        if not resolved:
            raise DestinationResolutionError("Não foi possível resolver o destino.") from None
        addresses = tuple(_parse_ip(value) for value in resolved)
    else:
        addresses = (literal,)

    # A mixed public/private DNS response is blocked in full: accepting just the
    # public answer would leave address selection and rebinding behavior unsafe.
    if any(_is_blocked_ip(address) for address in addresses):
        raise BlockedDestinationError("O destino informado não é permitido.")


def validate_public_url(url: str, *, resolver: Resolver = resolve_hostname) -> str:
    """Return a canonical public HTTP(S) URL or raise a domain exception.

    ``resolver`` is injectable so callers can test the policy without network
    access.  Every returned address must be globally routable.
    """

    if not isinstance(url, str) or not url:
        raise InvalidURLError("A URL é obrigatória.")
    if url != url.strip() or _CONTROL_OR_SPACE.search(url) or "\\" in url:
        raise InvalidURLError("A URL informada é inválida.")

    try:
        parsed = urlsplit(url)
        hostname = parsed.hostname
        port = parsed.port  # Access validates malformed/non-numeric ports.
    except ValueError as exc:
        raise InvalidURLError("A URL informada é inválida.") from exc

    scheme = parsed.scheme.casefold()
    if scheme not in _ALLOWED_SCHEMES:
        raise InvalidURLError("Apenas URLs HTTP ou HTTPS são permitidas.")
    if not parsed.netloc or hostname is None:
        raise InvalidURLError("A URL deve conter um hostname válido.")
    if parsed.username is not None or parsed.password is not None:
        raise InvalidURLError("Credenciais na URL não são permitidas.")

    canonical_host = _canonical_hostname(hostname)
    _validate_addresses(canonical_host, resolver)

    try:
        literal = ipaddress.ip_address(canonical_host)
    except ValueError:
        rendered_host = canonical_host
    else:
        rendered_host = f"[{canonical_host}]" if literal.version == 6 else canonical_host
    netloc = rendered_host if port is None else f"{rendered_host}:{port}"
    return urlunsplit((scheme, netloc, parsed.path, parsed.query, parsed.fragment))
