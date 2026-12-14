time: [17:00] [12-14-26]
agent: [ocean-api]
worktree: [641-695d18]
type: [test]
area: [backend]

tests/test_studio_relay.py now opens WebSockets through the relay: text echo and
binary frames both ways, only the allowlisted headers reach upstream (no
X-Forwarded-For, relay host), and an upstream 403 handshake ends as a close.
