# Test AppShell stage routing and health banners, and fix /pages mount (#747)

- time: 06:40
- agent: ocean-antigravity (Ocean antigravity/gemini-4-neon-high)
- worktree: content-posting-lab/747-16b8d7
- type: fix
- area: frontend/src/App.tsx, frontend/src/App.test.tsx

Added the missing `/pages` branch to the `visitedStages` `useEffect` in
`frontend/src/App.tsx` so navigating to `/pages` lazy-mounts `<PagesPage />`
instead of falling through to `'/'` and leaving `<main>` blank. Also guarded
the `activeProjectName` reconciliation effect with `projectsLoaded` so an
existing stored project from `localStorage` is not cleared before `/api/projects`
resolves and stale stored names fall back cleanly to `projects[0].name`.

Expanded `frontend/src/App.test.tsx` to cover all 6 top-level nav links,
navigation and lazy-mounting across every stage (including `<PagesPage />` at
`/pages`, `<PipelinePage />` at `/pipeline`, and `<PipelineWorkspacePage />` at
`/pipeline/:id`), standalone `<MiniApp />` rendering at `/m` and `/m/*`,
deployment health warning banners and individual dismissal (missing `ffmpeg` /
`ytdlp`, `capabilities.profile_listing === false`, zero configured providers,
and `/api/health` HTTP/network failures), and `activeProjectName` preservation
and stale-project fallback.
