"""The caller's network address, resolved without trusting anything the client can set."""

from fastapi import Request

from .config import get_settings


def forwarded_chain(request: Request) -> list[str]:
    return [x.strip() for x in request.headers.get("x-forwarded-for", "").split(",") if x.strip()]


def client_ip(request: Request) -> str:
    """Strategies (JEEVIA_CLIENT_IP_STRATEGY):
    * "hop:N" — the N-th X-Forwarded-For entry from the right (N = number of proxies we run behind; entries
      further left were written by the client and can be forged). "last" is hop:1.
    * "first" — left-most entry (only behind a proxy that strips incoming values).
    * "direct" — the socket peer.
    * any other value — the name of a header our proxy sets (e.g. "cf-connecting-ip", "true-client-ip").
    """
    strategy = get_settings().client_ip_strategy.strip().lower()
    peer = request.client.host if request.client else "unknown"
    if strategy == "direct":
        return peer[:64]
    chain = forwarded_chain(request)
    if strategy == "last":
        strategy = "hop:1"
    if strategy.startswith("hop:") or strategy == "first":
        if not chain:
            return peer[:64]
        if strategy == "first":
            return chain[0][:64]
        n = max(1, int(strategy.split(":", 1)[1] or 1))
        return chain[-n][:64] if len(chain) >= n else chain[0][:64]
    return (request.headers.get(strategy) or peer).strip()[:64]
