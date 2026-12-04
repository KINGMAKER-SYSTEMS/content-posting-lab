# Content Posting Lab — agent guide

> **Last updated:** 2026-12-03
> **Start here:** [`AGENTS.md`](AGENTS.md) — one-page summary at the top, then the
> ownership and contract sections. Those contracts are the rules for changes.

## What it is

Rising Tides' internal content pipeline: generate and clip short videos, burn
captions, and hand finished clips to the posting fleet. It is deployed on
Railway and stores its state on a mounted volume. It is not a single-user tool.

## Routing

- Linear `CON-NNN` issues belong to this repo (`KINGMAKER-SYSTEMS/content-posting-lab`).
  If an issue points at another repo, flag it as misrouted instead of guessing.
- Do not work on Campaign Hub, sales-agent or ocean-os code from here.

## Run, test, deploy

```bash
python app.py                 # API + built frontend on http://127.0.0.1:8000
cd frontend && npm run dev    # optional hot reload on :5173 (proxies /api to :8000)

pytest -q tests/<file>.py     # run the narrow test file for your change
python tools/ci_gate.py       # CI's offline suite (CI runs it on every PR; avoid on shared machines)
```

Deploy: Railway builds the `Dockerfile` (`CMD ["python", "main.py"]`, one worker,
volume at `/app/projects`). The Dockerfile copies explicit paths, so a new backend
module or directory must be added to its `COPY` lines. Check `/api/health` after deploy.

Test dependencies live in `requirements-dev.txt` (the production image
installs only `requirements.txt`): `pip install -r requirements.txt -r requirements-dev.txt`.

System tools on PATH: `ffmpeg`, `yt-dlp`, `tesseract`.

## Hard rules

- Telegram is send-only: no polling, forwarding, media sends or deletion. Sound
  assignments are sent only by an explicit request, never at startup.
- Do not write `telegram_config.json` or `page_roster.json` non-atomically; go
  through the data-layer services.
- Generation spend is fail-closed: a paid provider call needs a durable ledger
  debit first, and a zero daily budget is an emergency stop.
- Never log or return secrets, tokens or image bytes.

## Where things are

- Full architecture, persistent state and environment variables: the archived
  snapshot in [`docs/claude-md-2026-04-archive.md`](docs/claude-md-2026-04-archive.md)
  (dated, partly superseded by AGENTS.md).
- Runbook pages: `docs/` (for example `post-render-setup.md`, `visual-admission.md`,
  `external-pages.md`, `SCRAMBLER.md`).
- Log meaningful work as one new file in `events/`, named
  `events/YYYY-MM-DD-HHMM-<branch-slug>.md`, with the same fields as today
  (time in 24-hour `HH:MM`, agent, worktree, type, area). The root `events.md`
  and existing files in `events/` are history. Never edit, append to or delete
  them. Read the log as `events.md` first, then `events/` in filename order.
