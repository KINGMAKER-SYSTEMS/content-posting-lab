time: [04:43 UTC] [06-12-26]
agent: [codex on Maj and Studio]
worktree: [capability-correctness-gate]
type: [CI fix]
area: [capability performance verification]

After #565, the capability workflow treated correctness failures as advisory alongside timing thresholds. The ordinary backend run excludes the capability performance file.

Run six correctness cases as a blocking step. Run three timing cases separately and make only their known latency threshold assertions advisory. The workflow requires complete reports from both runs and verifies the exact timing cases and pytest outcome.

All 11 report classification fixtures passed on both Maj and Studio. Maj also executed the exact workflow commands offline against the verified #560, #555 and #559 integration. All six correctness and three timing cases passed and both JSON reports validated.
