# Give the Lab's performance checks their own public CI runner

Time: 01:22
Agent: Codex
Worktree: codex/lab-ci-self-hosted-perf (GitHub branch)
Type: CI
Area: Offline verification

Issue #539 reported that capability performance checks were exempted from
the backend gate. Run that file on a separate hosted VM with latency
enforcement, and have the existing backend check require both named jobs.
Keep the regular suites on public GitHub runners. The Lab is public and
the private shared picker is unavailable to it. Moving public PR jobs to
a company runner pool is still open under #539.
