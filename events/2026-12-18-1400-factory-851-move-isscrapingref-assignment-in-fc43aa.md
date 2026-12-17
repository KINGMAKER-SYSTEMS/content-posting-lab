# Move the isScrapingRef assignment into an effect

- time: 14:00
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/851-1198d0
- type: lint fix
- area: frontend/src/pages/Captions.tsx

`Captions.tsx` assigned `isScrapingRef.current = isScraping` during render, which
`eslint-plugin-react-hooks` reports as `react-hooks/refs`. The assignment now
happens in a `useEffect` keyed on `isScraping`, so the `shouldReconnect` callback
still reads the current value without writing a ref while rendering.

Verified with `node node_modules/eslint/bin/eslint.js src/pages/Captions.tsx`
in `frontend/`: the `react-hooks/refs` error is gone. Two unrelated pre-existing
errors remain in that file (a `react-hooks/set-state-in-effect` at line 334) and
in `src/hooks/useWebSocket.ts` (purity, immutability); this change does not touch
them.
