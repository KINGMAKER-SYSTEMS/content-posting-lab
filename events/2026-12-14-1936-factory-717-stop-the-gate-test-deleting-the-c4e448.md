time: [19:36] [12-14-26]
agent: [ocean-antigravity]
worktree: [717-c4e448]
type: [fix]
area: [tests]

tests/test_agent_renders.py: isolated the ocean_gate.sh tests into tmp_path/scripts
with a stub agent_render.py so they never read, write or unlink the real
logs/ocean_gate.jsonl audit file. Added gate test coverage for empty/whitespace/unset
SSH_ORIGINAL_COMMAND, newline and carriage-return injection, unparsable quotes,
bogus subcommands, leading python3 flags (-I), symlinked agent_render.py targets,
the no-interpreter `<script> status ...` form, and unwritable log directories
exiting 126 with `could not write the gate log`.
