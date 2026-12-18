# Map Cloudflare failures in email auto-create to 502

- time: 11:07
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/932-803f37
- type: bug fix
- area: routers/email_routing.py

`auto_create_for_page` wrapped only `create_rule` in `_cf_upstream()`; the
earlier `list_rules()` and `list_destinations()` calls ran bare, so a Cloudflare
5xx, timeout or bad token surfaced as an unhandled 500 instead of a retryable
502. Both calls now run inside `with _cf_upstream():`, matching the other
proxied CF routes.

Verified with `pytest -q tests/test_email_routing_api.py
tests/test_email_routing_lockdown.py
tests/test_email_destinations_and_slack_scrub.py`: 189 passed, including two
new tests where `list_rules` and then `list_destinations` raise
`httpx.ConnectError` and the response is 502 with no `create_rule` call.
