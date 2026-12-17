# Fix the intake email preview to match the minted alias

- time: 04:36
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/843-df3ad0
- type: bug fix
- area: frontend/src/pages/Pipeline.tsx (IntakeModal step-1 preview)

`IntakeModal` built the "Will become" alias preview with a local sanitizer that
only stripped leading/trailing hyphens and hardcoded
`@risingtidesviral.com`, while the backend (`routers/pipeline.py`
`_slug_alias` / `_mint_random_alias`) also strips dots, maps disallowed
characters differently, falls back to `unknown`, and uses the configured
`CF_EMAIL_DOMAIN`. Typing `!!!` previewed a random risingtidesviral.com
address but minted `unknown@<configured domain>`; typing `..foo..` previewed
`..foo..@risingtidesviral.com` but minted `foo@<domain>`.

The preview rules now live in `frontend/src/lib/aliasPreview.ts`
(`slugAlias`, `previewIntakeEmail`), mirroring the server's slug rules
including the `unknown` fallback, with the domain taken from the anonymous
`GET /api/email/status` response (`configured` + `domain`) instead of a
constant. `IntakeModal` fetches that status once on mount and renders the
preview through the helper. Tests in `frontend/src/lib/aliasPreview.test.ts`
cover exactly the inputs from the issue (`!!!`, `..foo..`), strip behavior
(`_` kept), and domain fallback.
