time: [12:06] [12-14-26]
agent: [ocean-studio]
worktree: [675-da4e9f]
type: [fix]
area: [backend]

routers/burn.py rename_folder (PATCH /api/burn/folders/rename): the `src_path ==
dst_path` no-op branch is now checked before the `dst_path.exists()` collision
(409) branch. When the new leaf sanitizes to the current leaf, dst_path is
src_path, which always exists, so the 409 fired first and the documented no-op
was unreachable: renaming 'alpha' to 'alpha' or ' alpha ' answered
"A folder named alpha already exists here". Same-name renames now return
200 {ok: true, old_folder, new_folder} with disk untouched. Test added:
test_burn_folder_rename_same_name_noop in tests/test_burn_and_captions_api.py
(videos folder and clips/ folder, exact and padded/upper-case names).
Verified with `pytest -q tests/test_burn_and_captions_api.py -k folder_rename`
(5 passed).