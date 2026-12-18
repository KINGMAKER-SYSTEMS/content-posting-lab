# Apply the RFC 5987 / latin-1-safe Content-Disposition guard to routers/video.py

- time: 16:45
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/737-e95133
- type: bug fix
- area: routers/video.py, services/content_disposition.py

Follow-up to PR #639. `routers/video.py` built all five of its
`Content-Disposition` headers by f-stringing a name straight into the header
(`download_all` ~959, `bulk_download` ~1027, `color_correct` ~1110/~1138,
`color_correct_bulk` ~1280). Every job id and source clip stem is
caller-controlled, so a job id or filename with a curly apostrophe, em-dash
or emoji would raise UnicodeEncodeError when Starlette latin-1-encodes the
header and fail the download; quotes and CR/LF could also break the header.

The sanitizer from #639 moved to `services/content_disposition.py` (public
`attachment_content_disposition(stem, fallback_stem, extension)`), and
`routers/burn.py` now imports it instead of carrying its own private copies
(`_fold_ascii`, `_ascii_attachment_name`, `_attachment_content_disposition`
removed; same behavior, still `.zip`). All five video-router responses use
the shared builder: ASCII names keep the exact previous header form; anything
else gets an ASCII folded `filename=` plus an RFC 5987 `filename*` value.

New `tests/test_video_content_disposition.py` pins the mode: an ASCII job id
keeps the exact header; a non-ASCII job id (`clé`) answers 200 with a
latin-1-legal header instead of a UnicodeEncodeError; bulk and CC-bulk zips
stay ASCII and quoted-string-safe; a `café.mp4` color-correct download
streams with folded `cafe_cc.mp4` plus `filename*`.

Verified: `pytest -q tests/test_video_content_disposition.py` (5 passed),
`pytest -q tests/test_video_api.py tests/test_burn_and_captions_api.py`
(114 passed), `pytest -q tests/test_burn_overlay_confinement.py` (13 passed).
