# Prefer-const fix for alignment preview captions

- time: 18:11
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/806-649423
- type: lint fix
- area: frontend/src/pages/Burn.tsx

`handleAlignPreview` declared `let captions = [...selectedCaptionItems]` and only
mutated the array (Fisher-Yates swap) rather than reassigning the binding, so
`@typescript-eslint/prefer-const` failed `eslint .` on main. Changed the binding
to `const`. Verified with `cd frontend && npx eslint src/pages/Burn.tsx` (exit 0,
no output).
