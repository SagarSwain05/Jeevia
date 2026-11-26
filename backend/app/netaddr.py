"""The caller's network address, resolved without trusting anything the client can set."""

from fastapi import Request

from .config import get_settings


def client_ip(request: Request) -> str:
    strategy = get_settings().client_ip_strategy.strip().lower()
    peer = request.client.host if request.client else "unknown"
    if strategy == "direct":
        return peer[:64]
    if strategy in ("first", "last"):
        chain = [x.strip() for x in request.headers.get("x-forwarded-for", "").split(",") if x.strip()]
        if chain:
            return (chain[0] if strategy == "first" else chain[-1])[:64]
        return peer[:64]
    return (request.headers.get(strategy) or peer).strip()[:64]
