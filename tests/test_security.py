from __future__ import annotations

import socket
from typing import cast

import pytest

from app.security import (
    BlockedDestinationError,
    DestinationResolutionError,
    GetAddrInfoResult,
    IntGetAddrInfoRecord,
    InvalidURLError,
    guarded_getaddrinfo,
    validate_public_url,
)

PUBLIC_V4 = "93.184.216.34"
PUBLIC_V6 = "2606:2800:220:1:248:1893:25c8:1946"


def resolver_for(*addresses: str):
    return lambda _hostname: addresses


@pytest.mark.parametrize("scheme", ["http", "https"])
def test_accepts_public_http_and_https(scheme: str) -> None:
    result = validate_public_url(
        f"{scheme}://Example.COM./media?id=1",
        resolver=resolver_for(PUBLIC_V4, PUBLIC_V6),
    )

    assert result == f"{scheme}://example.com/media?id=1"


@pytest.mark.parametrize(
    "url",
    [
        "",
        "   ",
        "example.com/video",
        "https:///missing-host",
        "https://example.com:invalid/video",
        "https://user:password@example.com/video",
        "https://example.com\\@127.0.0.1/video",
        "https://exa mple.com/video",
        "file:///etc/passwd",
        "data:text/plain,test",
        "ftp://example.com/media",
    ],
)
def test_rejects_missing_malformed_or_non_http_url(url: str) -> None:
    called = False

    def resolver(_hostname: str):
        nonlocal called
        called = True
        return (PUBLIC_V4,)

    with pytest.raises(InvalidURLError):
        validate_public_url(url, resolver=resolver)

    assert called is False


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost",
        "http://LOCALHOST.",
        "http://service.localhost",
        "http://service.localhost.",
    ],
)
def test_rejects_localhost_without_dns(url: str) -> None:
    called = False

    def resolver(_hostname: str):
        nonlocal called
        called = True
        return (PUBLIC_V4,)

    with pytest.raises(BlockedDestinationError):
        validate_public_url(url, resolver=resolver)

    assert called is False


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "127.255.255.255",
        "10.0.0.1",
        "172.16.0.1",
        "172.31.255.254",
        "192.168.1.1",
        "169.254.1.1",
        "0.0.0.0",
        "100.64.0.1",
        "224.0.0.1",
        "::1",
        "fc00::1",
        "fdff::1",
        "fe80::1",
        "::",
        "ff02::1",
        "::ffff:127.0.0.1",
        "::ffff:10.0.0.1",
    ],
)
def test_rejects_non_public_ip_literals(address: str) -> None:
    host = f"[{address}]" if ":" in address else address

    with pytest.raises(BlockedDestinationError):
        validate_public_url(f"https://{host}/media", resolver=resolver_for(PUBLIC_V4))


def test_accepts_public_ip_literal_without_dns() -> None:
    called = False

    def resolver(_hostname: str):
        nonlocal called
        called = True
        return ("127.0.0.1",)

    result = validate_public_url(f"https://{PUBLIC_V4}/media", resolver=resolver)

    assert result == f"https://{PUBLIC_V4}/media"
    assert called is False


def test_accepts_hostname_only_when_all_dns_answers_are_public() -> None:
    result = validate_public_url(
        "https://media.example/video",
        resolver=resolver_for(PUBLIC_V4, PUBLIC_V6),
    )

    assert result == "https://media.example/video"


@pytest.mark.parametrize(
    "answers",
    [
        ("10.1.2.3",),
        (PUBLIC_V4, "192.168.1.10"),
        (PUBLIC_V6, "fe80::1"),
    ],
)
def test_rejects_private_or_mixed_dns_answers(answers: tuple[str, ...]) -> None:
    with pytest.raises(BlockedDestinationError):
        validate_public_url("https://media.example/video", resolver=resolver_for(*answers))


@pytest.mark.parametrize(
    "resolver",
    [
        resolver_for(),
        lambda _hostname: (_ for _ in ()).throw(socket.gaierror("technical detail")),
        resolver_for("not-an-ip"),
    ],
)
def test_resolution_failure_is_sanitized(resolver) -> None:
    with pytest.raises(DestinationResolutionError) as captured:
        validate_public_url("https://unresolvable.example/video", resolver=resolver)

    assert "technical detail" not in str(captured.value)


def addrinfo_record(address: str) -> IntGetAddrInfoRecord:
    if ":" in address:
        return (socket.AF_INET6, socket.SOCK_STREAM, 6, "", (address, 443, 0, 0))
    return (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443))


def test_guarded_getaddrinfo_returns_the_exact_approved_records() -> None:
    records = [addrinfo_record(PUBLIC_V4), addrinfo_record(PUBLIC_V6)]
    calls: list[tuple[object, ...]] = []

    def delegate(
        host: str | bytes | None,
        port: str | bytes | int | None,
        family: int = 0,
        type: int = 0,
        proto: int = 0,
        flags: int = 0,
    ) -> GetAddrInfoResult:
        calls.append((host, port, family, type, proto, flags))
        return records

    result = guarded_getaddrinfo(
        "media.example",
        443,
        socket.AF_UNSPEC,
        socket.SOCK_STREAM,
        6,
        socket.AI_ADDRCONFIG,
        delegate=delegate,
    )

    assert result is records
    assert calls == [
        (
            "media.example",
            443,
            socket.AF_UNSPEC,
            socket.SOCK_STREAM,
            6,
            socket.AI_ADDRCONFIG,
        )
    ]


def test_guarded_getaddrinfo_blocks_rebinding_on_connection_resolution() -> None:
    safe_url = validate_public_url("https://media.example/video", resolver=resolver_for(PUBLIC_V4))
    answers = iter(
        [
            [addrinfo_record(PUBLIC_V4)],
            [addrinfo_record("127.0.0.1")],
        ]
    )

    def rebound_delegate(
        _host: str | bytes | None,
        _port: str | bytes | int | None,
        _family: int = 0,
        _type: int = 0,
        _proto: int = 0,
        _flags: int = 0,
    ) -> GetAddrInfoResult:
        return next(answers)

    approved = guarded_getaddrinfo("media.example", 443, delegate=rebound_delegate)

    with pytest.raises(BlockedDestinationError):
        guarded_getaddrinfo("media.example", 443, delegate=rebound_delegate)

    assert safe_url == "https://media.example/video"
    assert approved == [addrinfo_record(PUBLIC_V4)]


def test_guarded_getaddrinfo_rejects_private_literal_before_delegate() -> None:
    called = False

    def delegate(
        _host: str | bytes | None,
        _port: str | bytes | int | None,
        _family: int = 0,
        _type: int = 0,
        _proto: int = 0,
        _flags: int = 0,
    ) -> GetAddrInfoResult:
        nonlocal called
        called = True
        return [addrinfo_record(PUBLIC_V4)]

    with pytest.raises(BlockedDestinationError):
        guarded_getaddrinfo("::ffff:10.0.0.1", 443, delegate=delegate)

    assert called is False


def test_guarded_getaddrinfo_rejects_localhost_before_delegate() -> None:
    called = False

    def delegate(
        _host: str | bytes | None,
        _port: str | bytes | int | None,
        _family: int = 0,
        _type: int = 0,
        _proto: int = 0,
        _flags: int = 0,
    ) -> GetAddrInfoResult:
        nonlocal called
        called = True
        return [addrinfo_record(PUBLIC_V4)]

    with pytest.raises(BlockedDestinationError):
        guarded_getaddrinfo("LOCALHOST.", 443, delegate=delegate)

    assert called is False


@pytest.mark.parametrize(
    "records",
    [
        [addrinfo_record("192.168.1.1")],
        [addrinfo_record(PUBLIC_V4), addrinfo_record("10.0.0.1")],
        [],
    ],
)
def test_guarded_getaddrinfo_rejects_private_mixed_or_empty_results(
    records: list[IntGetAddrInfoRecord],
) -> None:
    def delegate(
        _host: str | bytes | None,
        _port: str | bytes | int | None,
        _family: int = 0,
        _type: int = 0,
        _proto: int = 0,
        _flags: int = 0,
    ) -> GetAddrInfoResult:
        return records

    expected = BlockedDestinationError if records else DestinationResolutionError
    with pytest.raises(expected):
        guarded_getaddrinfo("media.example", 443, delegate=delegate)


def test_guarded_getaddrinfo_sanitizes_delegate_and_malformed_results() -> None:
    def failing_delegate(
        _host: str | bytes | None,
        _port: str | bytes | int | None,
        _family: int = 0,
        _type: int = 0,
        _proto: int = 0,
        _flags: int = 0,
    ) -> GetAddrInfoResult:
        raise socket.gaierror("secret resolver detail")

    with pytest.raises(DestinationResolutionError) as failed:
        guarded_getaddrinfo("media.example", 443, delegate=failing_delegate)
    assert "secret resolver detail" not in str(failed.value)

    malformed = cast(
        GetAddrInfoResult,
        [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (123, 443))],
    )
    with pytest.raises(DestinationResolutionError) as invalid:
        guarded_getaddrinfo("media.example", 443, delegate=lambda *args: malformed)
    assert "123" not in str(invalid.value)
