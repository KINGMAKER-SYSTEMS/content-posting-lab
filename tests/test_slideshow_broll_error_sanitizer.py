"""Direct unit tests for routers.slideshow._sanitize_error_text.

`_sanitize_error_text` builds the redacted 400 detail surfaced from
yt-dlp/curl stderr when a broll_url fetch fails (userinfo in URLs, query
strings, `Bearer`/`Basic` credentials, token/cookie-style key=value pairs,
and long opaque tokens). These tests pin each redaction class directly so a
regex edit that stops stripping a secret cannot pass silently.
"""

from routers.slideshow import _sanitize_error_text


def test_redacts_userinfo_in_url():
    out = _sanitize_error_text("ERROR: unable to download video data from https://alice:s3cr3t-pw@example.com/x/clip.mp4")
    assert "alice" not in out
    assert "s3cr3t-pw" not in out
    assert "[redacted]@" in out
    assert "https://[redacted]@example.com/x/clip.mp4" in out


def test_redacts_query_string_and_fragment():
    sig = "dGhpc2lzYXNpZ25lZHNpZ25hdHVyZQ1234"
    out = _sanitize_error_text(f"curl: (22) failed https://cdn.example/clip.mp4?sig={sig}&x=1#frag")
    assert sig not in out
    assert "frag" not in out
    assert "https://cdn.example/clip.mp4" in out


def test_redacts_bearer_credential():
    token = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"  # 35 chars, would also hit the long-run rule
    out = _sanitize_error_text(f'error: request failed: 401, Authorization: Bearer {token}, url: https://api.example/v1')
    assert token not in out
    assert "Bearer [redacted]" in out


def test_redacts_basic_credential():
    out = _sanitize_error_text("stderr: WWW-Authenticate: Basic dXNlcjpwYXNzd29yZA==")
    assert "dXNlcjpwYXNzd29yZA==" not in out
    assert "Basic [redacted]" in out


def test_redacts_token_key_value_pair():
    out = _sanitize_error_text("yt-dlp: unable to extract video data: token=abc123 denied")
    assert "abc123" not in out
    assert "token=[redacted]" in out


def test_redacts_cookie_key_value_pair():
    out = _sanitize_error_text("curl: cookie=session-cookie-value-here denied")
    assert "session-cookie-value-here" not in out
    assert "cookie=[redacted]" in out


def test_redacts_long_opaque_blob():
    blob = "QmFzZTY0T2xhbElkZW50aWZpZXJXaXRoUGFk"  # 35-char base64-like run
    out = _sanitize_error_text(f"signature mismatch {blob} while fetching")
    assert blob not in out
    assert "[redacted]" in out


def test_truncates_to_400_characters():
    head_marker = "HEAD-MARKER"
    tail_marker = "TAIL"
    text = head_marker + " " + "boom " * 200 + tail_marker
    out = _sanitize_error_text(text)
    assert len(out) == 400
    assert out.endswith(tail_marker)
    # Truncation keeps the most recent stderr, not its head.
    assert head_marker not in out


def test_short_text_passes_through_unchanged():
    text = "HTTP error 404 - requested format is not available"
    assert _sanitize_error_text(text) == text
