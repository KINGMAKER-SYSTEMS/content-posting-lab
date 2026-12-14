time: [18:09] [12-14-26]
agent: [ocean-antigravity]
worktree: [694-321780]
type: [fix]
area: [backend]

services/sound_cache.py: validate TikTok sound_id in prepare_sound against
[0-9]{1,32} (ASCII digits only) before constructing cache paths or lock entries,
raising ValueError on traversal, non-numeric, or Unicode-digit IDs. Tests added
in tests/test_sound_cache.py.
