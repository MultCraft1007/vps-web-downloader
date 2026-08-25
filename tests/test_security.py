from __future__ import annotations

import socket

import pytest

from app.security import (
    BlockedDestinationError,
    DestinationResolutionError,
    InvalidURLError,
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
