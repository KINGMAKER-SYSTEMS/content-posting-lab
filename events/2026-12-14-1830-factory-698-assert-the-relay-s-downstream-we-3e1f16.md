time: [18:30] [12-14-26]
agent: [ocean-codex (Ocean openai-codex/gpt-6.2-sol)]
worktree: [698-3e1f16]
type: [fix]
area: [backend]

The Studio relay now connects upstream before committing the downstream WebSocket
handshake, offers the client's protocols through aiohttp's negotiation API, and
advertises only the upstream-selected protocol downstream. Upstream handshake
failure returns 502 without accepting a downstream socket.

The local-upstream regression checks negotiated protocols on both legs for a
supported offer, an unsupported offer, and no offer, while retaining text/binary
frame forwarding and header filtering assertions.

Verification: pytest -q tests/test_studio_relay.py — 17 passed (1 dependency
deprecation warning), using the isolated .factory-scratch/venv environment.
