time:      [14:26] [12-11-26]
agent:     [claude] [claude-code]
worktree:  ci/nightly-capability-perf
type:      [gh-actions]
area:      [infra]

The "capabilities performance" job ran on every PR and every push to main (1.3 to 1.4 minutes of hosted runner each time) but gated nothing: its only test step is continue-on-error and the "backend" check had it in `needs:` without reading its result, a leftover from #565. It now lives in its own workflow, .github/workflows/capabilities-performance.yml, on a nightly schedule plus workflow_dispatch, with the same job name and steps. tests.yml keeps backend suite, backend and frontend unchanged apart from dropping the perf job from backend's `needs:`. AGENTS.md now says where the perf file runs; its old text described a blocking first step that the workflow no longer has. The backend suite installs its Python dependencies uncached in about 35 s, but they include torch and the CUDA wheels (several GB), so a GitHub cache would not restore faster and would crowd the 10 GB repo cache; no caching was added.
_________________________________________________________________________________
