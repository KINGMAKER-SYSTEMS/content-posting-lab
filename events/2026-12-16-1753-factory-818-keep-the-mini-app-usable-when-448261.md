# Mini App: keep the request form usable when a submit fails

- time: 17:53
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/818-448261
- type: bugfix
- area: frontend/src/pages/MiniApp.tsx

`MiniApp.tsx` had one `error` state for both the initial load and the request
form, so a transient 500 on `POST /api/miniapp/requests` replaced the whole app
with the fatal screen that tells the poster to open the app from Telegram or ask
an admin to link their account, and threw away the typed request.

The fatal load error is now `loadError` (the render guard and its Telegram-link
hint are unchanged) and a failed submit sets `submitError`, rendered as a
`role="alert"` line inside the request form. The textarea, the page selector and
both tabs stay, and the next attempt clears the line. No API change.

`frontend/src/pages/MiniApp.test.tsx` is new (the page had no test file):

- A failed POST keeps the textarea value and the selected page, shows the
  server `detail` inline, never renders the Telegram-link message, and sends the
  trimmed text with the chosen `page_id`. A second, successful attempt clears the
  inline error and the form. A failed initial load still shows the fatal screen.
- Auth headers come from `window.Telegram.WebApp.initData` when present (even
  with `?dev=` in the URL) and otherwise from the `?dev=` query param as `X-Dev-Poster-Id`.

Checked with `cd frontend && npx vitest run src/pages/MiniApp.test.tsx` (5
passed), `npx tsc --noEmit -p tsconfig.app.json` and `npx eslint` on both files.
With the component restored to its previous bytes the two submit tests fail, so
they cover the fix.
