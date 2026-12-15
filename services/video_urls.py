"""Validation for interactive video download URL entry points."""

from urllib.parse import urlsplit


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
