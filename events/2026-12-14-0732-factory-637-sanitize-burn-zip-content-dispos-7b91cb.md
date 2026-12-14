time: [07:32] [12-14-26]
agent: [ocean-deepseek]
worktree: [637-7b91cb]
type: [fix]
area: [backend]

`GET /api/burn/zip/{batch_id}` built `Content-Disposition` from the batch's
free-form `label`, so a Unicode label (curly apostrophe, em-dash, emoji) made
Starlette's latin-1 header encoding raise, and quotes/semicolons/CR-LF could
break the header. Because the only temp-ZIP cleanup lived in the stream
generator's `finally`, every failed download leaked the whole archive in
`/tmp`. `routers/burn.py` now builds the header with `_fold_ascii`,
`_ascii_attachment_name` and `_attachment_content_disposition`: an always-ASCII
quoted `filename=` (unsafe characters dropped, batch id as fallback, capped at
120 characters so the header stays within server limits) plus an RFC 5987
percent-encoded `filename*` when the label is not plain ASCII; a plain ASCII
label keeps its exact existing filename. The route unlinks the temp file when
response construction raises and keeps a `BackgroundTask(safe_unlink)` as a net
for a stream that never starts (`safe_unlink` is idempotent). Tests in
`tests/test_burn_and_captions_api.py` cover a Unicode label saved through the
rename route, a raw header-breaking label in `batch_meta.json`, an unchanged
ASCII label, emoji-only and over-long labels, and the no-leak-on-failure path.
Verified with `pytest -q tests/test_burn_and_captions_api.py` (51 passed).
