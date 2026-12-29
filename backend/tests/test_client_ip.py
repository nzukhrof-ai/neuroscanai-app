"""The real client IP: X-Forwarded-For is believed only from a trusted proxy."""

from ipaddress import ip_network

import pytest
from starlette.requests import Request

from app.core.client_ip import client_ip
from app.core.config import Settings

PROXY = (ip_network("10.0.0.5/32"),)


def make_request(peer: str | None, *forwarded: str) -> Request:
    headers = [(b"x-forwarded-for", value.encode()) for value in forwarded]
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": headers,
        "client": (peer, 1234) if peer else None,
    }
    return Request(scope)


def test_without_trusted_proxies_the_header_is_ignored() -> None:
    assert client_ip(make_request("203.0.113.9", "198.51.100.1"), ()) == "203.0.113.9"


def test_header_from_an_untrusted_peer_is_ignored() -> None:
    # Someone connecting directly cannot claim to be another address.
    assert client_ip(make_request("203.0.113.9", "198.51.100.1"), PROXY) == "203.0.113.9"


def test_trusted_proxy_gives_the_rightmost_address() -> None:
    assert client_ip(make_request("10.0.0.5", "198.51.100.1"), PROXY) == "198.51.100.1"


def test_spoofed_entries_on_the_left_are_ignored() -> None:
    # The client sent "1.2.3.4"; the proxy appended the address it really saw.
    request = make_request("10.0.0.5", "1.2.3.4, 198.51.100.1")
    assert client_ip(request, PROXY) == "198.51.100.1"


def test_chain_of_trusted_proxies_is_skipped() -> None:
    trusted = (ip_network("10.0.0.0/24"),)
    request = make_request("10.0.0.5", "198.51.100.1, 10.0.0.7")
    assert client_ip(request, trusted) == "198.51.100.1"


def test_several_header_lines_are_read_in_order() -> None:
    request = make_request("10.0.0.5", "1.2.3.4", "198.51.100.1")
    assert client_ip(request, PROXY) == "198.51.100.1"


def test_malformed_entry_falls_back_to_the_peer() -> None:
    assert client_ip(make_request("10.0.0.5", "not-an-ip"), PROXY) == "10.0.0.5"


def test_trusted_proxy_without_header_gives_the_proxy() -> None:
    assert client_ip(make_request("10.0.0.5"), PROXY) == "10.0.0.5"


def test_ipv6_client() -> None:
    assert client_ip(make_request("10.0.0.5", "2001:db8::1"), PROXY) == "2001:db8::1"


def test_missing_client_is_reported_as_unknown() -> None:
    assert client_ip(make_request(None), PROXY) == "unknown"


def test_settings_parse_trusted_proxies(settings: Settings) -> None:
    changed = Settings(_env_file=None, trusted_proxies="127.0.0.1, 172.16.0.0/12")
    assert [str(n) for n in changed.trusted_proxy_networks] == ["127.0.0.1/32", "172.16.0.0/12"]
    assert settings.trusted_proxy_networks == ()


def test_settings_refuse_a_bad_proxy_entry(settings: Settings) -> None:
    with pytest.raises(ValueError, match="does not appear to be an IPv4 or IPv6"):
        Settings(_env_file=None, trusted_proxies="127.0.0.1, caddy")


def tunnel_request(peer: str, *visitor: str, forwarded: str = "1.2.3.4") -> Request:
    headers = [(b"cf-connecting-ip", value.encode()) for value in visitor]
    headers.append((b"x-forwarded-for", forwarded.encode()))
    return Request(
        {"type": "http", "method": "GET", "path": "/", "headers": headers, "client": (peer, 1)}
    )


@pytest.mark.parametrize(
    ("peer", "visitor", "expected"),
    [
        ("10.0.0.5", ["198.51.100.1"], "198.51.100.1"),
        ("10.0.0.5", ["2001:db8::7"], "2001:db8::7"),
        ("203.0.113.9", ["198.51.100.1"], "203.0.113.9"),  # not the tunnel: not believed
        ("10.0.0.5", [], "10.0.0.5"),  # never X-Forwarded-For instead
        ("10.0.0.5", ["not-an-ip"], "10.0.0.5"),
        ("10.0.0.5", ["198.51.100.1", "1.1.1.1"], "10.0.0.5"),
    ],
)
def test_behind_the_tunnel_the_visitor_is_in_cf_connecting_ip(  # D256
    peer: str, visitor: list[str], expected: str
) -> None:
    assert client_ip(tunnel_request(peer, *visitor), PROXY, "cf-connecting-ip") == expected


def test_cf_connecting_ip_is_ignored_unless_it_is_asked_for() -> None:
    assert client_ip(tunnel_request("10.0.0.5", "198.51.100.1"), PROXY) == "1.2.3.4"
