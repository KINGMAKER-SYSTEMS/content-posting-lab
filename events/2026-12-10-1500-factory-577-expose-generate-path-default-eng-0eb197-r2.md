time: [15:00] [10-12-26]
agent: [ocean-claude] [ocean-claude]
worktree: [factory/577-expose-generate-path-default-eng-0eb197]
type: [bugfix]: Issue #577 review finding
area: [backend]: Generate path status fallback detection

`replicate_fallback_enabled` no longer requires the `wan-t2v` id. It is true when `local.paid_fallback` is on and any configured chain steps from a local engine to a Replicate-module provider (for example `local-wan-i2v` then `wan-i2v-fast`, or `local-h3-vertical` then `h3-highspeed`). Added a test over several order files.
