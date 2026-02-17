"""
CDP endpoint helpers (safety + normalization).

We use CDP to attach Playwright to an existing browser instance (Chrome, fingerprint
browser, etc.). For safety, we default to loopback-only endpoints to avoid exposing
remote-debugging to the network by accident.
"""

from __future__ import annotations

import ipaddress
import os
import re
import socket
from typing import Optional
from urllib.parse import urlparse


_PORT_RE = re.compile(r"^\d{2,5}$")


def _env_bool(name: str, default: bool = False) -> bool:
    v = (os.environ.get(name, "") or "").strip().lower()
    if not v:
        return default
    return v in {"1", "true", "yes", "on"}


def normalize_cdp_endpoint(endpoint: Optional[str]) -> Optional[str]:
    """Normalize a CDP endpoint into a URL Playwright can consume.

    Accepted shorthands:
      - "9222" -> "http://127.0.0.1:9222"
      - "127.0.0.1:9222" -> "http://127.0.0.1:9222"
      - "localhost:9222" -> "http://localhost:9222"

    Otherwise returns the original string (trimmed).
    """
    if endpoint is None:
        return None
    s = str(endpoint).strip()
    if not s:
        return None

    if _PORT_RE.match(s):
        port = int(s)
        return f"http://127.0.0.1:{port}"

    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", s):
        # host:port (or host:port/path)
        if re.match(r"^[^/]+:\d{2,5}($|/)", s):
            return "http://" + s

    return s


def _is_loopback_ip(ip: str) -> bool:
    try:
        return ipaddress.ip_address(ip).is_loopback
    except Exception:
        return False


def is_loopback_host(host: str) -> bool:
    """Return True if host resolves only to loopback addresses."""
    h = (host or "").strip().lower()
    if not h:
        return False
    if h in {"localhost", "127.0.0.1", "::1"}:
        return True

    # Strip IPv6 brackets
    if h.startswith("[") and h.endswith("]"):
        h = h[1:-1]
        if _is_loopback_ip(h):
            return True

    try:
        infos = socket.getaddrinfo(h, None)
    except Exception:
        return False

    addrs = []
    for _family, _socktype, _proto, _canonname, sockaddr in infos:
        try:
            ip = sockaddr[0]
            addrs.append(ip)
        except Exception:
            continue
    if not addrs:
        return False
    return all(_is_loopback_ip(ip) for ip in addrs)


def assert_cdp_endpoint_safe(endpoint: str, *, allow_remote: Optional[bool] = None) -> None:
    """Raise ValueError if the endpoint is not loopback (unless allowed)."""
    ep = normalize_cdp_endpoint(endpoint) or ""
    if not ep:
        raise ValueError("Empty CDP endpoint")

    if allow_remote is None:
        allow_remote = _env_bool("TWITTER_POSTER_ALLOW_REMOTE_CDP", False)

    u = urlparse(ep)
    scheme = (u.scheme or "").lower()
    if scheme not in {"http", "https", "ws", "wss"}:
        raise ValueError(f"Unsupported CDP endpoint scheme: {scheme or '(none)'}")

    host = u.hostname or ""
    if allow_remote:
        return
    if not is_loopback_host(host):
        raise ValueError(
            f"Refusing non-loopback CDP endpoint host={host!r}. "
            "Set TWITTER_POSTER_ALLOW_REMOTE_CDP=1 to override."
        )


def assert_base_url_safe(base_url: str, *, allow_remote: Optional[bool] = None) -> None:
    """Same as assert_cdp_endpoint_safe, but for local API base URLs."""
    assert_cdp_endpoint_safe(base_url, allow_remote=allow_remote)

