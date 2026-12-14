time: [19:48] [12-13-26]
agent: [ocean-deepseek]
worktree: [611-46a51b]
type: [test]
area: [backend]

New tests/test_import_legacy_endpoint.py covers routers/projects.py
`import_legacy_content` and `_symlink_files`, which had no test. The
tests run inside the autouse `isolated_projects_root` fixture so the
legacy source trees live under the temporary workspace: 409 when the
`legacy-imports` project already exists; only the listed extensions are
linked, case-insensitively (.MP4/.mov/.WebM yes, .txt/.aiff no); links are
absolute and resolve to the source bytes; nested paths flatten with '_' and
the colliding second file is skipped; only missing source dirs give zero
counts with empty details; 25 files per category count 25 while the summary
lists 20 names; and an OSError from `Path.symlink_to` is logged as
"Failed to symlink" and skipped rather than failing the import. The
"target already exists" skip is exercised through `_symlink_files` directly,
because the endpoint always builds a fresh project directory.
