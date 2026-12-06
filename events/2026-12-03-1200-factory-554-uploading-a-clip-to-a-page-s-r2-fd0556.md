# Unique R2 key for page clip uploads

- time: 12:00
- agent: ocean-claude (claude-code/claude-sonnet-5-5)
- worktree: 554-fd0556
- type: fix
- area: routers/pipeline.py upload-presign, PipelineWorkspace.tsx

`presign_upload` now prefixes the sanitized file name with an 8-hex random part
(`<uuid8>-<name>`), so two uploads named `video.mp4` no longer overwrite each
other in a page's R2 folder. The UI shows the returned stored name.
