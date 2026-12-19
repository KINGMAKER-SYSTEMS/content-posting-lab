# Unit-test the broll error sanitizer redaction

- time: 13:09
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/966-4d6b04
- type: test coverage
- area: routers/slideshow.py

`_sanitize_error_text` is the redaction that keeps yt-dlp/curl stderr
credentials out of the 400 detail built when a `broll_url` fetch fails, but
it was only reached indirectly by one fallback test. Added
`tests/test_slideshow_broll_error_sanitizer.py` with direct unit tests for
each redaction class (userinfo in URLs, query strings and fragments,
`Bearer`/`Basic` credentials, `token=`/`cookie=` key=value pairs, 32+-char
opaque runs), plus the trailing 400-character bound and pass-through of
short, secret-free text. No product code changed.

Verified with `pytest -q tests/test_slideshow_broll_error_sanitizer.py`
(10 passed).
