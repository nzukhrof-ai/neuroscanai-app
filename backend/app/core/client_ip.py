"""The visitor's real IP address, for per-IP rate limits and the audit log.

X-Forwarded-For is believed only when the connection comes from a trusted proxy (Caddy).
Anyone else could put any address in that header, to dodge a limit or to get someone else
blocked. Behind a trusted proxy we read the header from the right: the proxy appends the address
it saw, so the rightmost address that is not itself a trusted proxy is the real client. Entries
further left were sent by the client and are ignored.

Behind a Cloudflare Tunnel (CLIENT_IP_HEADER=cf-connecting-ip, D256) the visitor is in
CF-Connecting-IP, which Cloudflare always writes itself. It is believed under the same condition,
and X-Forwarded-For is then not read at all.

Uvicorn must run with --no-proxy-headers, so it does not rewrite the client address itself.
"""

from collections.abc import Sequence
from ipaddress import IPv4Address, IPv6Address, ip_address

from starlette.requests import Request

from app.core.config import IPNetwork

UNKNOWN_CLIENT = "unknown"


def _parse(value: str) -> IPv4Address | IPv6Address | None:
    try:
        return ip_address(value.strip())
    except ValueError:
        return None


def _is_trusted(address: IPv4Address | IPv6Address, trusted: Sequence[IPNetwork]) -> bool:
    return any(address in network for network in trusted)


def client_ip(
    request: Request, trusted: Sequence[IPNetwork], header: str = "x-forwarded-for"
) -> str:
    peer = request.client.host if request.client else ""
    peer_address = _parse(peer)
    if peer_address is None or not _is_trusted(peer_address, trusted):
        return peer or UNKNOWN_CLIENT

    if header != "x-forwarded-for":
        values = request.headers.getlist(header)
        address = _parse(values[0]) if len(values) == 1 else None
        return peer if address is None else str(address)

    hops = [hop for value in request.headers.getlist("x-forwarded-for") for hop in value.split(",")]
    for hop in reversed(hops):
        address = _parse(hop)
        if address is None:
            # The proxy never writes a malformed entry; do not guess past one.
            return peer
        if not _is_trusted(address, trusted):
            return str(address)
    return peer
