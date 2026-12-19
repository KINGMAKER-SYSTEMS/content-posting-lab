# Cover post-render page-id header refusals in `_authorize`

- time: 08:51
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/960-a2a04e
- type: test
- area: tests/test_post_render_jobs.py, routers/post_renders.py

`_authorize` refuses a missing `X-RT-Page-Id`, a padded one, one longer than 512
characters, and a header page id that differs from `body.request.page_id`
(404), but only the valid-header and missing-bearer paths were tested.

Added `test_submit_page_id_header_refusals_enqueue_nothing`, parametrized over
`POST /api/control-plane/v1/post-renders` with the bearer set and header values
`None`, `" acct:x"`, `"x" * 513` and `"acct:x"` (body page id `page-a`),
asserting 400/400/400/404 and that the jobs table stays empty and `run_one()`
claims nothing. Mutation-checked: dropping the whitespace/length check in
`_authorize` fails the padded and too-long cases.

Verified with `TMPDIR=$PWD/.factory-scratch/tmp
.factory-scratch/venv/bin/python -m pytest -q tests/test_post_render_jobs.py -k
"page_id_header_refusals or routes_require_auth"`: 5 passed.
