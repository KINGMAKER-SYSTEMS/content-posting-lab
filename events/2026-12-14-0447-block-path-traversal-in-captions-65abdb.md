time: [04:47] [12-14-26]
agent: [ocean-deepseek]
worktree: [630-65abdb]
type: [fix]
area: [backend]

routers/captions.py confines every caller-supplied caption batch name to one
real, non-symlinked direct child of the project's captions/ dir. New helpers
_valid_batch_name / _batch_name / _caption_dir / _batch_dir reject traversal
("..", "../..", absolute paths), ".", dot-prefixed names, separators and
symlinked entries with HTTP 400, and turn get_project_caption_dir's ValueError
into 400 instead of 500. rename-batch validates both old_name and new_name
(previously new_name was only string-scrubbed and old_name was raw),
export/{username} validates the username/batch dir and refuses a symlinked
captions.csv, and _run_pipeline rejects a scraped username like "@.." with an
"Invalid profile URL" error event before it writes frames/ or captions.csv.
Tests in tests/test_captions_path_safety.py assert the 400s and that a sentinel
file in the projects volume root stays byte-identical.
