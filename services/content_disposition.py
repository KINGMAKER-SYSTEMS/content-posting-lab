"""Shared attachment Content-Disposition helpers.

PR #639 gave `routers/burn.py` a latin-1-safe zip-name builder; #737 moves it
here so every attachment response (including `routers/video.py`) gets the same
ASCII/RFC 5987 guard instead of f-stringing a name straight into the header.
"""

import re
import unicodedata
from urllib.parse import quote

# Characters that would end the quoted-string, start a new header parameter or
# split the header (CR/LF), plus every other C0/DEL control character.
_DISPOSITION_UNSAFE_CHARS = re.compile(r'["\\;\x00-\x1f\x7f]')

# A name stem is free-form, so bound what one Content-Disposition may carry:
# servers cap header size (h11 defaults to 16 KiB) and `filename*` percent-encodes
# up to three bytes per character.
_DISPOSITION_MAX_STEM_CHARS = 120


def fold_ascii(text: str) -> str:
    """Fold `text` to printable ASCII with no header-breaking characters.

    Quotes, backslashes, semicolons and control characters are dropped, every
    non-ASCII character is decomposed away where it can be (`é` becomes `e`) and
    otherwise dropped, whitespace is collapsed, and leading/trailing dots and
    spaces go so the result can neither grow a path segment nor break out of the
    quoted string.
    """
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    folded = _DISPOSITION_UNSAFE_CHARS.sub("", folded)
    folded = " ".join(folded.split())
    return folded.strip(". ")


def ascii_attachment_name(name: str, fallback_stem: str) -> str:
    """Fold a free-form stem into a plain ASCII stem usable in a quoted string.

    Starlette encodes header values as latin-1 when it builds a response, so a
    stem carrying a curly apostrophe, em-dash or emoji would raise
    UnicodeEncodeError and fail the download. The returned stem is the
    always-safe `filename=` parameter; a name with nothing left to keep falls
    back to the caller's fallback stem, then to `"file"`.
    """
    return fold_ascii(name) or fold_ascii(fallback_stem) or "file"


def attachment_content_disposition(
    stem: str, fallback_stem: str, extension: str = ".zip"
) -> str:
    """Build an attachment Content-Disposition for `{stem}{extension}`.

    A plain ASCII stem keeps its exact `filename="{stem}{extension}"` form.
    Anything else also carries the RFC 5987 `filename*` value, percent-encoded
    UTF-8, so the browser still shows the operator's name (quotes and newlines
    arrive encoded, never as raw header bytes).
    """
    stem = stem[:_DISPOSITION_MAX_STEM_CHARS]
    filename = f"{stem}{extension}"
    ascii_name = f"{ascii_attachment_name(stem, fallback_stem)}{extension}"
    header = f'attachment; filename="{ascii_name}"'
    if ascii_name != filename:
        header += "; filename*=UTF-8''" + quote(filename, safe="")
    return header
