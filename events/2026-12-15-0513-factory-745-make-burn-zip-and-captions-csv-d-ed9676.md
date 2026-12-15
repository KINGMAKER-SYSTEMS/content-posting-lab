# Send API key on Burn ZIP and Captions CSV downloads (#745)

- time: 05:13
- agent: ocean-antigravity (Ocean antigravity/gemini-4-neon-high)
- worktree: content-posting-lab/745-ed9676
- type: bug fix
- area: frontend/src/lib/api.ts, frontend/src/pages/Burn.tsx, frontend/src/pages/Captions.tsx

Added `downloadApiFile(path, filename)` in `frontend/src/lib/api.ts` using
`fetchApiResponse` so binary/file downloads carry `x-api-key`, save the response
blob via an object URL (revoked afterwards), and throw extracted server error
text on non-2xx responses. Replaced the unauthenticated anchor/`window.open`
downloads in `Burn.tsx` (`downloadBatchZip`) and `Captions.tsx` (`exportCsv`,
header `Download CSV`, and `CaptionHistory` per-batch `CSV`) to use
`downloadApiFile` and surface failures as error notifications. Added unit tests
covering `x-api-key`, 200 blob downloads, and 401 error notifications in
`api.test.ts`, `Burn.test.tsx`, and `Captions.test.tsx`.
