"""ABN commands must finish their process tree before returning or cancelling."""

import asyncio
import os
import shlex
import signal
import sys
from pathlib import Path

import pytest

from services.abn_subprocess import _sh


async def _wait_for_file(path):
    async def wait():
        while not path.exists() or not path.read_text():
            await asyncio.sleep(0.01)
        return int(path.read_text())

    return await asyncio.wait_for(wait(), 5)


def _running(pid):
    # Orphans can briefly remain as zombies until init reaps them. They cannot
    # keep rendering; their status distinguishes them from running processes.
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    stat = Path(f"/proc/{pid}/stat")
    if stat.exists():  # Linux; macOS promptly reaps orphaned processes.
        try:
            return stat.read_text().rsplit(")", 1)[1].split()[0] != "Z"
        except FileNotFoundError:
            return False
    return True


async def _wait_stopped(pid):
    async def wait():
        while _running(pid):
            await asyncio.sleep(0.01)

    await asyncio.wait_for(wait(), 5)


def _tree_command(tmp_path):
    child = (
        "import os, pathlib, time; "
        f"pathlib.Path({str(tmp_path / 'child.pid')!r}).write_text(str(os.getpid())); "
        "time.sleep(60)"
    )
    parent = (
        "import subprocess, sys; "
        f"subprocess.Popen([sys.executable, '-c', {child!r}]).wait()"
    )
    # A compound command ensures there is a shell above the Python child.
    return f"cd {shlex.quote(str(tmp_path))} && {shlex.quote(sys.executable)} -c {shlex.quote(parent)}; :"


@pytest.mark.asyncio
async def test_sh_preserves_exit_status_and_combined_output():
    code, output = await _sh("printf 'out'; printf 'err' >&2; exit 7")
    assert code == 7
    assert output == "outerr"


@pytest.mark.asyncio
@pytest.mark.parametrize("interruption", ["timeout", "cancel"])
async def test_sh_stops_descendants_and_reaps_shell(monkeypatch, tmp_path, interruption):
    original_spawn = asyncio.create_subprocess_shell
    spawned = []

    async def capture_spawn(*args, **kwargs):
        proc = await original_spawn(*args, **kwargs)
        spawned.append(proc)
        return proc

    monkeypatch.setattr(asyncio, "create_subprocess_shell", capture_spawn)
    task = asyncio.create_task(_sh(_tree_command(tmp_path), timeout=2 if interruption == "timeout" else 30))
    child_pid = None
    try:
        child_pid = await _wait_for_file(tmp_path / "child.pid")
        proc = spawned[0]
        assert os.getpgid(child_pid) == proc.pid
        if interruption == "cancel":
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            assert await task == (124, "timeout")

        assert proc.returncode is not None
        with pytest.raises(ChildProcessError):
            os.waitpid(proc.pid, os.WNOHANG)
        await _wait_stopped(child_pid)
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        # This PID was written by the child started above; clean up even if an
        # assertion fails against a broken implementation.
        if child_pid and _running(child_pid):
            os.kill(child_pid, signal.SIGKILL)


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["spawn", "reap"])
async def test_sh_cancellation_waits_for_pending_spawn_or_reap(monkeypatch, tmp_path, phase):
    original_spawn = asyncio.create_subprocess_shell
    paused = asyncio.Event()
    resume = asyncio.Event()
    spawned = []

    async def delayed_spawn(*args, **kwargs):
        proc = await original_spawn(*args, **kwargs)
        spawned.append(proc)
        if phase == "spawn":
            paused.set()
            await resume.wait()
        else:
            original_wait = proc.wait

            async def delayed_wait():
                paused.set()
                await resume.wait()
                return await original_wait()

            proc.wait = delayed_wait
        return proc

    monkeypatch.setattr(asyncio, "create_subprocess_shell", delayed_spawn)
    task = asyncio.create_task(_sh(_tree_command(tmp_path), timeout=30))
    child_pid = None
    try:
        child_pid = await _wait_for_file(tmp_path / "child.pid")
        if phase == "spawn":
            await asyncio.wait_for(paused.wait(), 5)
        task.cancel()
        if phase == "reap":
            await asyncio.wait_for(paused.wait(), 5)
            task.cancel()  # A second cancellation must not interrupt reaping.
        await asyncio.sleep(0)
        assert not task.done()
        resume.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 5)
        assert spawned[0].returncode is not None
        with pytest.raises(ChildProcessError):
            os.waitpid(spawned[0].pid, os.WNOHANG)
        await _wait_stopped(child_pid)
    finally:
        resume.set()
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if child_pid and _running(child_pid):
            os.kill(child_pid, signal.SIGKILL)

