# Keep the Playwright profile-listing answer stable across calls

- time: 09:01
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/967-58fcae
- type: bug fix
- area: scraper/frame_extractor.py

`_playwright_import_error()` cached only the flag `_playwright_available = False`
and returned the module global `_playwright_missing_error`, which stayed None
until `_require_playwright_for_profile_listing()` ran. On a deployment without
Playwright (the production image) the first `profile_listing_available()`
answered False and every later call answered True. `/api/health`'s
`capabilities.profile_listing` reported the capability after any earlier check,
and `list_profile_videos()` took the Playwright branch and surfaced a bare
import error instead of `ProfileListingUnavailable`.

The import failure is now cached together with the flag, and a False flag
without a stored error re-runs `importlib.util.find_spec` instead of answering
None. Verified with `tests/test_profile_listing_availability.py`: with
`find_spec` raising ModuleNotFoundError and the module globals reset, the first
and second calls answer False and `_require_playwright_for_profile_listing()`
raises `ProfileListingUnavailable`; `list_profile_videos` reports the same
after an earlier availability check.
