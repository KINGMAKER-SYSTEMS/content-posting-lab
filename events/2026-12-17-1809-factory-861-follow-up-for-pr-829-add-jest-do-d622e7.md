# Document the Node 20 requirement for frontend tests

- time: 18:09
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/861-d622e7
- type: docs
- area: frontend/README.md

Follow-up for PR #829. PR #829's event entry noted that the studio Mac's
default Homebrew `node` is v26, whose built-in `localStorage` is not the DOM
one, so every jsdom vitest test fails at import in `workflowStore.ts`. CI uses
Node 20.

`frontend/README.md` now has a "Node version" section naming Node 20 (matching
`.github/workflows/tests.yml`), pointing at `nvm use`, and explaining the
Node 26 `localStorage`/jsdom failure. `frontend/.nvmrc` pins `20`. No product or
test code changed; the jest-dom matcher alternative from the issue was not
taken.
