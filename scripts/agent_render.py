#!/usr/bin/env python3
"""Queue a local ComfyUI render on the Content Lab agent API.

The token comes from the environment. The default server is the Studio's
Content Lab on 127.0.0.1:8000, so this can be run over ssh on that machine.

    AGENT_RENDER_TOKEN=... AGENT_RENDER_REQUESTER=rt-ops \\
        python scripts/agent_render.py submit --engine local-wan-t2v \\
        --prompt "a quiet harbor" --reason "ocean room" --json

    python scripts/agent_render.py status <id> --json
    python scripts/agent_render.py list --json

Environment:
    AGENT_RENDER_TOKEN      Secret sent as X-Agent-Token (required).
    AGENT_RENDER_REQUESTER  Requester name for ``list``. When
                            AGENT_RENDER_TOKENS holds exactly one
                            ``name=token`` pair, that name is the default.
    AGENT_RENDER_URL        Base URL (default http://127.0.0.1:8000).
    AGENT_RENDER_TOKENS     Optional ``name=token,...`` map. Used only to
                            fill in a single token or the requester name
                            when the two variables above are unset.
"""

from __future__ import annotations

import argparse
import hmac
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


def _pairs() -> list[tuple[str, str]]:
    raw = os.environ.get("AGENT_RENDER_TOKENS", "").strip()
    found: list[tuple[str, str]] = []
    for part in raw.split(","):
        part = part.strip()
        if not part or "=" not in part:
            continue
        name, token = part.split("=", 1)
        name, token = name.strip(), token.strip()
        if name and token:
            found.append((name, token))
    return found


def _same(left: str, right: str) -> bool:
    left_b, right_b = left.encode("utf-8"), right.encode("utf-8")
    if len(left_b) != len(right_b):
        return False
    return hmac.compare_digest(left_b, right_b)


def credentials(requester_flag: str | None) -> tuple[str, str | None]:
    """Return ``(token, requester)`` from the environment and an optional flag."""
    token = os.environ.get("AGENT_RENDER_TOKEN", "").strip()
    requester = (requester_flag or os.environ.get("AGENT_RENDER_REQUESTER", "")).strip()
    pairs = _pairs()
    if not token and len(pairs) == 1:
        token = pairs[0][1]
        requester = requester or pairs[0][0]
    if token and not requester:
        for name, secret in pairs:
            if _same(secret, token):
                requester = name
                break
    if not token:
        raise SystemExit("AGENT_RENDER_TOKEN is not set")
    return token, requester or None


def _base() -> str:
    return os.environ.get("AGENT_RENDER_URL", "http://127.0.0.1:8000").rstrip("/")


def _call(method: str, path: str, token: str, payload: dict | None = None) -> tuple[int, str]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(_base() + path, data=data, method=method)
    request.add_header("X-Agent-Token", token)
    request.add_header("Accept", "application/json")
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")


def _image(value: str | None) -> str | None:
    if value is None:
        return None
    if value.startswith("data:"):
        return value
    return str(Path(value).expanduser().resolve())


def _emit(as_json: bool, status: int, body: str) -> int:
    if as_json:
        sys.stdout.write(body if body.endswith("\n") else body + "\n")
    elif status >= 400:
        try:
            detail = json.loads(body).get("detail", body)
        except json.JSONDecodeError:
            detail = body
        sys.stderr.write(f"{status}: {detail}\n")
    else:
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError:
            parsed = body
        sys.stdout.write(json.dumps(parsed, indent=2) + "\n")
    return 0 if status < 400 else 1


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agent_render.py")
    sub = parser.add_subparsers(dest="command", required=True)

    submit = sub.add_parser("submit", help="queue one local render")
    submit.add_argument("--engine", required=True)
    submit.add_argument("--prompt", required=True)
    submit.add_argument("--reason", required=True)
    submit.add_argument("--params", help="JSON object of provider params")
    submit.add_argument("--start-image", help="absolute image path or data URI")
    submit.add_argument("--end-image", help="absolute image path or data URI")
    submit.add_argument("--name")
    submit.add_argument("--json", action="store_true", help="print the response JSON")

    status = sub.add_parser("status", help="read one render job")
    status.add_argument("job_id")
    status.add_argument("--json", action="store_true", help="print the response JSON")

    listing = sub.add_parser("list", help="list this requester's recent jobs")
    listing.add_argument("--requester")
    listing.add_argument("--json", action="store_true", help="print the response JSON")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    token, requester = credentials(getattr(args, "requester", None))
    if args.command == "submit":
        payload: dict = {"engine": args.engine, "prompt": args.prompt, "reason": args.reason}
        if args.name:
            payload["name"] = args.name
        start, end = _image(args.start_image), _image(args.end_image)
        if start:
            payload["start_image"] = start
        if end:
            payload["end_image"] = end
        if args.params:
            try:
                params = json.loads(args.params)
            except json.JSONDecodeError as exc:
                raise SystemExit(f"--params is not JSON: {exc}") from exc
            if not isinstance(params, dict):
                raise SystemExit("--params must be a JSON object")
            payload["params"] = params
        status, body = _call("POST", "/api/agent/renders", token, payload)
        return _emit(args.json, status, body)
    if args.command == "status":
        status, body = _call("GET", f"/api/agent/renders/{args.job_id}", token)
        return _emit(args.json, status, body)
    if requester is None:
        raise SystemExit("pass --requester or set AGENT_RENDER_REQUESTER")
    query = urllib.parse.urlencode({"requester": requester})
    status, body = _call("GET", "/api/agent/renders?" + query, token)
    return _emit(args.json, status, body)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except urllib.error.URLError as exc:
        sys.stderr.write(f"agent render API unreachable: {exc.reason}\n")
        raise SystemExit(1) from exc
