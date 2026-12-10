# Generate path status contract for HQ

HQ (rt-ops) reads `generate_path` from `GET /api/health`. This endpoint is
anonymous: no key is required. The Railway address may run
`services/studio_relay.py` in relay mode (`CONTENT_LAB_RELAY_ORIGIN` set),
forwarding the Studio Lab's response body byte-for-byte. The JSON body is
identical whether HQ reaches the Lab directly or through that relay.

This is the additive status contract introduced by #577 / PR #578. A Lab
revision that predates that contract can omit `generate_path`; collectors must
treat a missing object as unknown, never infer the Generate path from the
separate ComfyUI provider-health signal.

## JSON fields and scope

`generate_path` is a top-level object in the health response. Its two fields
have this exact shape (other health fields are omitted here):

```json
{
  "generate_path": {
    "default_engine": "comfyui",
    "replicate_fallback_enabled": true
  }
}
```

| Field | Type | Meaning |
| --- | --- | --- |
| `default_engine` | `"comfyui"` or `"replicate"` | Configured default for `POST /api/video/generate` when the `provider` form field is omitted; that request asks for `wan-t2v`. ComfyUI requires ordering on, a configured local target, and a local-first chain for that default provider. |
| `replicate_fallback_enabled` | boolean | Whether the effective backend-order configuration permits a local-to-Replicate fallback under `local.paid_fallback`. This is permission, not proof that a fallback occurred or that the default request is free. |

Read the pair together. `comfyui` + `true` configures a local default with a
permitted paid fallback. `comfyui` + `false` configures a local default whose
chain cannot fall back to paid generation. `replicate` + `true` means the
default **is the paid Replicate call**, not that this request has a fallback
from another engine. With ordering off, `replicate` + `false` also means a
direct paid default: disabling backend ordering does not disable hosted
generation.

These fields are a pure configuration read of `CONTENT_LAB_BACKEND_ORDER`,
the selected order file (`providers/backend_order.json` for `on`), and the
ComfyUI target: `COMFYUI_URL`, or the worker queue selected by
`LOCAL_WORKER_KEY` when no URL is set. Unset or `off` disables ordering; a file
path selects an operator-owned order file. A missing or malformed order file
disables ordering and logs an alert.

Health must not run a network probe on the event loop or block the 60-second
single-flight executable-refresh contract in `tests/test_health_tool_latency.py`.
A configured URL need not be reachable, and a configured worker queue need not
have an online worker. The two fields do not assert current ComfyUI availability
or free capacity. They expose no URL, host, key or other secret.

Explicit provider choices and individual job outcomes can differ from the
default. Per-job truth stays in that job entry's `served_provider`, `billing`
(`local` or `hosted`) and `backend_attempts`. Agent renders and other
`local_only` requests never fall back to paid providers, regardless of
`replicate_fallback_enabled`.

## Configuration examples

Each example shows only the `generate_path` portion of the response and uses
the shipped order file, except for the explicit `paid_fallback` override.

### Ordering off

`CONTENT_LAB_BACKEND_ORDER` is unset or `off` (the default), even if a ComfyUI
target is configured. The default `wan-t2v` request goes directly to Replicate.
Production reports this default until an operator enables ordering.

```json
{
  "generate_path": {
    "default_engine": "replicate",
    "replicate_fallback_enabled": false
  }
}
```

### Ordering on with a ComfyUI URL

`CONTENT_LAB_BACKEND_ORDER=on` and `COMFYUI_URL` is set. The shipped
`local-wan-t2v` then `wan-t2v` chain has `local.paid_fallback: true`.

```json
{
  "generate_path": {
    "default_engine": "comfyui",
    "replicate_fallback_enabled": true
  }
}
```

### Ordering on in worker mode

`CONTENT_LAB_BACKEND_ORDER=on`, `COMFYUI_URL` is unset and `LOCAL_WORKER_KEY`
is set. The worker queue is the configured ComfyUI target. This answer remains
the same before a worker checks in; it does not promise a worker is available.

```json
{
  "generate_path": {
    "default_engine": "comfyui",
    "replicate_fallback_enabled": true
  }
}
```

### Paid fallback disabled

Ordering is on with a local target (URL or worker queue), and the selected
order file sets `local.paid_fallback: false`. The default chain serves locally,
waits, or fails; it never reaches its hosted twin.

```json
{
  "generate_path": {
    "default_engine": "comfyui",
    "replicate_fallback_enabled": false
  }
}
```

### Ordering on without a local target

With the shipped file enabled but neither `COMFYUI_URL` nor `LOCAL_WORKER_KEY`
set, the default is paid even though the order file permits Replicate fallback.

```json
{
  "generate_path": {
    "default_engine": "replicate",
    "replicate_fallback_enabled": true
  }
}
```

## Corroborating logs

Backend-order messages go to the Lab service's stdout. In relay mode, read the
Studio Lab's service output; the relay is forwarding requests, not generating.

| Message | Meaning |
| --- | --- |
| `backend-order: local engine <id> unavailable (<reason>); serving from the hosted twin` | The local engine changed to unavailable. This warning is logged on state changes, not on every job; it alone does not prove a hosted call occurred. |
| `backend-order: local engine <id> is back` | A later job observed the local engine available again. |
| `backend-order fallback job=... asked=... served=... after=...` | This job was served by a later entry in its chain; inspect `asked` and `served` with the saved job entry. |
| `ALERT backend-order: ...` | An ordering/configuration failure, for example all backends in a job's chain failed, the order file was unusable, or vision verdict authority lacked a passing agreement. Read the remaining message to identify the failure. |

`/api/debug/logs` exposes an in-memory ring buffer, lost on restart. It needs
the browser `APP_API_KEY` when configured (`X-API-Key` or Bearer), plus
`X-Agent-Key` matching `MINIAPP_AGENT_KEY` when configured. On a deployed Lab,
an unset `MINIAPP_AGENT_KEY` disables debug routes with 503. It is not an
anonymous replacement for service stdout or the health endpoint.

## Verify the collector input

Replace the placeholder host with the Lab or relay address. No credentials or
generation request are needed:

```bash
curl --fail --silent --show-error 'https://lab.example/api/health' | jq '.generate_path'
```

Compare the result with the running configuration above. `null` means this
response does not supply the contract; record it as unknown. This read checks
reported configuration, not whether an individual render used a paid provider.
