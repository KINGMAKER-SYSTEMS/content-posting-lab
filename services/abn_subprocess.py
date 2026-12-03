"""Owned shell commands used by the ABN factory and tools."""
import asyncio
import os
import signal


async def _join(task):
    """Wait through repeated cancellation and return the latest cancellation."""
    cancelled = None
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError as exc:
            cancelled = exc
        except Exception:
            break  # The caller reads the task's result or exception.
    return cancelled


async def _kill_and_reap(proc):
    # The shell may already have exited while descendants still hold its pipe.
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    waiter = asyncio.create_task(proc.wait())
    cancelled = await _join(waiter)
    waiter.result()
    return cancelled


async def _sh(cmd, timeout=600, *, spawn_lock=None):
    if spawn_lock is not None:
        await spawn_lock.acquire()
    try:
        spawn = asyncio.create_task(asyncio.create_subprocess_shell(
            cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
        ))
        try:
            proc = await asyncio.shield(spawn)
        except asyncio.CancelledError as original:
            # A cancelled spawn may still create a child; claim and reap it.
            await _join(spawn)
            if not spawn.cancelled() and spawn.exception() is None:
                await _kill_and_reap(spawn.result())
            raise original
    finally:
        if spawn_lock is not None:
            spawn_lock.release()

    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except (asyncio.TimeoutError, asyncio.CancelledError) as original:
        cancelled = await _kill_and_reap(proc)
        if isinstance(original, asyncio.CancelledError):
            raise original
        if cancelled is not None:
            raise cancelled
        return 124, "timeout"
    return proc.returncode or 0, (out or b"").decode(errors="replace")
