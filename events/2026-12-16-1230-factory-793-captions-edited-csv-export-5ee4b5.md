# Captions: Export CSV includes edited table text

- time: 12:30
- agent: ocean-api (Ocean anthropic/claude-sonnet-5-5), AgentsWorld factory run
- worktree: content-posting-lab/793-5ee4b5
- type: bug fix + regression test
- area: frontend/src/pages/Captions.tsx, frontend/src/pages/Captions.test.tsx

The table's Export CSV downloaded the backend's original CSV whenever a scrape had
finished, ignoring caption edits. It now serializes the current rows locally when any
row differs from its OCR result (file named `<username>_captions.csv`), and still
downloads the backend CSV when nothing was edited. The regression test feeds rows
through the socket, edits a textarea, clicks Export CSV and checks the Blob text.
