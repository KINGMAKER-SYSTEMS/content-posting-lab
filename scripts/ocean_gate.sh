#!/bin/bash
# SSH ForceCommand for the Ocean agent on the Studio.
#
# authorized_keys (one line, the repo path is this file's absolute path):
#   command="/absolute/path/to/content-posting-lab/scripts/ocean_gate.sh",restrict ssh-ed25519 AAAA... ocean-rt-hq
#
# $SSH_ORIGINAL_COMMAND may only be:
#   python3 <this repo>/scripts/agent_render.py submit|status|list ...
#   <this repo>/scripts/agent_render.py submit|status|list ...
#   launchctl kickstart -k gui/$(id -u)/com.risingtides.comfyui
# The uid is this SSH user's id. Anything else is refused and logged.
# The gate never passes the command to a shell.

set -u
export PATH="/usr/bin:/bin:/usr/sbin:/sbin"

HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd) || exit 126
PYTHON="/usr/bin/python3"
if [ ! -x "$PYTHON" ]; then
  PYTHON=$(command -v python3 || true)
fi
if [ -z "${PYTHON}" ]; then
  printf '%s\n' "refused: python3 is not available" >&2
  exit 126
fi

exec "$PYTHON" - "$HERE/agent_render.py" "$HERE/../logs/ocean_gate.jsonl" <<'PY'
from __future__ import annotations

import datetime
import json
import os
import re
import shlex
import sys

script_path = os.path.realpath(sys.argv[1])
log_path = os.path.realpath(sys.argv[2])
command = os.environ.get("SSH_ORIGINAL_COMMAND", "")


def redact(text: str) -> str:
    secrets = []
    token = os.environ.get("AGENT_RENDER_TOKEN", "")
    if token:
        secrets.append(token)
    for part in os.environ.get("AGENT_RENDER_TOKENS", "").split(","):
        if "=" in part:
            secret = part.split("=", 1)[1].strip()
            if secret:
                secrets.append(secret)
    for secret in secrets:
        if secret and secret in text:
            text = text.replace(secret, "[redacted]")
    text = re.sub(r"data:\S+", "data:[redacted]", text)
    return text[:500]


def write_log(result: str, reason: str) -> None:
    try:
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        record = {
            "ts": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "result": result,
            "reason": reason,
            "command": redact(command),
        }
        with open(log_path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError as exc:
        sys.stderr.write(f"refused: could not write the gate log ({exc})\n")
        raise SystemExit(126) from exc


def refuse(reason: str) -> None:
    write_log("refused", reason)
    sys.stderr.write(f"refused: {reason}\n")
    raise SystemExit(126)


def is_python(name: str) -> bool:
    base = os.path.basename(name)
    return base == "python" or base.startswith("python3")


def resolved_script(path: str) -> str | None:
    if os.path.basename(path) != "agent_render.py":
        return None
    try:
        real = os.path.realpath(path)
    except OSError:
        return None
    if real != script_path or not os.path.isfile(real):
        return None
    return real


if not command.strip():
    refuse("empty command")
if "\n" in command or "\r" in command or "\x00" in command:
    refuse("command contains a newline")
try:
    argv = shlex.split(command, posix=True)
except ValueError:
    refuse("could not parse the command")
if not argv:
    refuse("empty command")

uid = str(os.getuid())
launch = ["launchctl", "kickstart", "-k", f"gui/{uid}/com.risingtides.comfyui"]
exec_argv = None
kind = ""

if argv == launch:
    launchctl = "/bin/launchctl"
    if not os.path.isfile(launchctl):
        refuse("launchctl is not available")
    exec_argv = [launchctl, "kickstart", "-k", launch[-1]]
    kind = "launchctl"
elif is_python(argv[0]) and len(argv) >= 3 and not argv[1].startswith("-"):
    real = resolved_script(argv[1])
    if real is not None and argv[2] in {"submit", "status", "list"}:
        exec_argv = [sys.executable, real, argv[2], *argv[3:]]
        kind = argv[2]
elif not is_python(argv[0]):
    real = resolved_script(argv[0])
    if real is not None and len(argv) >= 2 and argv[1] in {"submit", "status", "list"}:
        exec_argv = [sys.executable, real, argv[1], *argv[2:]]
        kind = argv[1]

if exec_argv is None:
    refuse("command is not allowlisted")

write_log("allowed", kind)
os.execv(exec_argv[0], exec_argv)
PY
