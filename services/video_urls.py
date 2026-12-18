"""Validation for interactive video download URL entry points."""

import ipaddress
import socket
from urllib.parse import urlparse, urlsplit

_MAX_VIDEO_URL_CHARS = 4_096


def validate_video_url(value: object) -> str:
    """Return a trimmed HTTP(S) URL, never a downloader option or local path."""
    message = "video_url must be an http:// or https:// URL"
    if not isinstance(value, str):
        raise ValueError(message)
    url = value.strip()
    if any(ord(char) < 32 or ord(char) == 127 for char in url):
        raise ValueError(message)
    try:
        parsed = urlsplit(url)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
            raise ValueError(message)
        parsed.port  # Reject malformed ports as well as malformed hosts.
    except ValueError:
        raise ValueError(message) from None
    return url


def public_address(value: str) -> bool:
    """True only for a globally routable, non-multicast address."""
    try:
        addr = ipaddress.ip_address(value)
    except ValueError:
        return False
    return addr.is_global and not addr.is_multicast


def validate_public_video_url(
    url: object, *, resolver=None, label: str = "video_url"
) -> str:
    """Return a trimmed public http(s) URL resolving only to global addresses.

    Loopback, link-local, RFC1918, multicast and unresolvable hosts are refused
    so a downloader can never be pointed at this host or an internal service.
    """
    message = f"{label} must be a public http(s) URL"
    if (
        not isinstance(url, str)
        or not url
        or url != url.strip()
        or len(url) > _MAX_VIDEO_URL_CHARS
        or any(char.isspace() or ord(char) < 32 for char in url)
    ):
        raise ValueError(message)
    try:
        parsed = urlparse(url)
        port = parsed.port
    except ValueError:
        raise ValueError(message) from None
    if parsed.scheme not in {"http", "https"}:
        raise ValueError(message)
    hostname = parsed.hostname
    if not hostname or parsed.username is not None or parsed.password is not None:
        raise ValueError(message)
    lowered = hostname.rstrip(".").casefold()
    if (
        not lowered
        or lowered == "localhost"
        or lowered.endswith((".localhost", ".local", ".internal"))
    ):
        raise ValueError(message)
    try:
        literal = ipaddress.ip_address(lowered)
    except ValueError:
        literal = None
    if literal is not None:
        if not public_address(lowered):
            raise ValueError(message)
        return url
    try:
        canonical_hostname = lowered.encode("idna").decode("ascii").casefold()
    except UnicodeError:
        raise ValueError(message) from None
    if not canonical_hostname or len(canonical_hostname) > 253:
        raise ValueError(message)
    resolve_fn = socket.getaddrinfo if resolver is None else resolver
    resolve_port = port if port is not None else (443 if parsed.scheme == "https" else 80)
    try:
        answers = resolve_fn(canonical_hostname, resolve_port, type=socket.SOCK_STREAM)
    except OSError:
        raise ValueError(message) from None
    addresses = {
        str(answer[4][0])
        for answer in answers
        if isinstance(answer, tuple)
        and len(answer) >= 5
        and isinstance(answer[4], tuple)
        and answer[4]
    }
    if not addresses or any(not public_address(address) for address in addresses):
        raise ValueError(message)
    return url
