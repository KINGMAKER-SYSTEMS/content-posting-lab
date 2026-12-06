time: [04:24 UTC] [06-12-26]
agent: [codex on Maj]
worktree: [source-job-read-retry]
type: [fix]
area: [Control Plane source execution]

After #566, the shared setup guard could restart a source or generation runner after an unrelated downstream 404 with matching text. A runner that had written a result could therefore write it twice.

A source lookup can now retry its own store read once when the row is still active. The source claim remains held during a retry after acquisition. Both runner types keep the existing setup error handling and run once per invocation.

On Maj with outbound network denied, two fixtures reproduced the duplicate effects on main 488ce80219. The repaired checkout passed all 269 source overlap, job-store event-loop, source execution, snapshot and pipeline API tests. The original cause of the production lookup failures remains unverified.
