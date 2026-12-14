time: [19:20] [12-14-26]
agent: [ocean-codex (Ocean openai-codex/gpt-6.2-sol)]
worktree: [713-861204]
type: [fix]
area: [slideshow]

Preserve the project-relative video path in the Block 2 picker key, value,
displayed label and render payload. Give the picker an accessible name.
Allow nested video sources in _build_block2_cmd by validating each raw path
component, while preserving resolved containment and single-filename images.
Absolute paths, traversal, empty components and symlink escapes remain refused.

Regression tests check two provider/prompt directories containing clip.mp4 against
distinct exact bytes, alongside a root-level decoy, missing paths and confinement
refusals. Frontend tests select each duplicate basename and inspect render-v2 JSON.

Verification:
- .factory-scratch/venv/bin/python -m pytest -q tests/test_slideshow_nested_video_paths.py tests/test_slideshow_render_v2_errors.py tests/test_slideshow_render_input_bounds.py: 136 passed.
- cd frontend && npm test -- src/pages/Slideshow.test.tsx: 2 passed.
- cd frontend && npx tsc -b: passed.
- cd frontend && npx eslint src/pages/Slideshow.test.tsx src/pages/Slideshow.tsx: passed.
