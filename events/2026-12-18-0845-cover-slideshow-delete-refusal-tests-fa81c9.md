# Pin the single-file slideshow delete refusals

- time: 08:45
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/964-fa81c9
- type: tests
- area: routers/slideshow.py

The issue's sweep found that `delete_image`, `delete_audio` and
`delete_render` had no coverage: the upload/format/delete-all suites never
call them, so a dropped regex guard or a 404 turned into a silent
`{"deleted": ...}` would pass CI. No production code changed; this adds
`tests/test_slideshow_single_delete_refusals.py` only.

The file pins, for all three routes: a traversal filename
(`..%2Fsecret.png`, decoded `../secret.png`) and a dotfile
(`.hidden.png`) answer 400 `Invalid filename` with the aimed-at files
outside the slideshow directory surviving; a well-formed but absent name
(`ghost.png`) answers 404 with the route's own detail (`Image not found`,
`Audio not found`, `Render not found`).

One routing subtlety is documented in the test docstring: Starlette's
TestClient unquotes the path before routing, so the literal slash in
`..%2Fsecret.png` makes the router itself answer 404 before the handler
runs. The 400 contract is therefore asserted two ways: through HTTP for
`.hidden.png` (regex-refused, no slash involved), and directly against the
decoded handler argument for the traversal case, with the same 400 detail.
Either layer refusing still keeps exterior files intact.

Verified with
`.factory-scratch/tmp/venv/bin/python -m pytest -q -p no:cacheprovider
tests/test_slideshow_single_delete_refusals.py`: 12 passed; neighbouring
`tests/test_slideshow_delete_all.py` (3 passed) and
`tests/test_slideshow_formats_api.py` (13 passed) unchanged.
