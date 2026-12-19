# Refuse to overwrite a different slideshow format with a colliding slug

- time: 10:48
- agent: ocean-antigravity (Ocean antigravity/gemini-4-neon-high), AgentsWorld factory run
- worktree: content-posting-lab/942-50f306
- type: bugfix
- area: routers/slideshow.py

`save_format` in `routers/slideshow.py` derives the preset filename via `safe_slug(body.name)`, so distinct names that map to the same slug (e.g., `Meme? v2` vs `Meme: v2`, or two names sharing the first 64 characters) previously overwrote each other silently. `save_format` now checks an existing preset file before saving: if the existing file is unreadable or non-object JSON it returns HTTP 500 without overwriting, and if the stored `name` differs from `body.name.strip()` (or is missing/non-string) it returns HTTP 409 without modifying the existing preset. Updating the same format name continues to preserve `created_at`.

Verified with `uv run --python 3.12 --no-project --with pytest --with fastapi --with httpx --with pillow --with pydantic --with python-multipart -- python -m pytest -q --noconftest -p no:cacheprovider tests/test_slideshow_formats_api.py tests/test_slideshow_safe_slug.py`: 24 passed.
