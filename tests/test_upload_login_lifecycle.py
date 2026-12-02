"""Manual login children are bounded per account and reaped without pipes."""

import asyncio
import logging
import subprocess

import pytest
from fastapi import HTTPException

from routers import upload


@pytest.mark.asyncio
async def test_concurrent_login_reaped_and_retry_allowed(monkeypatch, caplog):
    monkeypatch.setattr(upload, "_login_tasks", {})
    monkeypatch.setattr(upload, "require_upload_runtime", lambda: None)
    caplog.set_level(logging.INFO)
    spawning = asyncio.Event()
    allow_spawn = asyncio.Event()
    children = []
    calls = []

    class Child:
        def __init__(self):
            self.pid = 5000 + len(children)
            self.exited = asyncio.Event()
            self.waited = asyncio.Event()

        async def wait(self):
            self.waited.set()
            await self.exited.wait()
            return 17

    async def spawn(*args, **kwargs):
        calls.append((args, kwargs))
        if len(calls) == 1:
            spawning.set()
            await allow_spawn.wait()
        child = Child()
        children.append(child)
        return child

    monkeypatch.setattr(upload.asyncio, "create_subprocess_exec", spawn)
    first = asyncio.create_task(upload.trigger_login("alice"))
    try:
        await asyncio.wait_for(spawning.wait(), 1)
        # The account is reserved even while process creation is suspended.
        with pytest.raises(HTTPException) as duplicate:
            await upload.trigger_login("alice")
        assert duplicate.value.status_code == 409
        allow_spawn.set()
        assert (await first)["pid"] == 5000
        await asyncio.wait_for(children[0].waited.wait(), 1)
        with pytest.raises(HTTPException) as duplicate:
            await upload.trigger_login("alice")
        assert duplicate.value.status_code == 409

        # Independent accounts may still open their own login.
        assert (await upload.trigger_login("bob"))["pid"] == 5001
        assert len(calls) == 2
        assert all(kwargs["stdout"] == subprocess.DEVNULL and
                   kwargs["stderr"] == subprocess.DEVNULL for _, kwargs in calls)

        alice_task = upload._login_tasks["alice"]
        children[0].exited.set()
        await asyncio.wait_for(alice_task, 1)
        assert "alice" in caplog.text and "17" in caplog.text
        assert (await upload.trigger_login("alice"))["pid"] == 5002
    finally:
        allow_spawn.set()
        for child in children:
            child.exited.set()
        await asyncio.gather(first, *list(upload._login_tasks.values()), return_exceptions=True)


@pytest.mark.asyncio
async def test_disconnected_request_does_not_release_starting_login(monkeypatch):
    monkeypatch.setattr(upload, "_login_tasks", {})
    monkeypatch.setattr(upload, "require_upload_runtime", lambda: None)
    spawning = asyncio.Event()
    allow_spawn = asyncio.Event()
    exited = asyncio.Event()

    class Child:
        pid = 42

        async def wait(self):
            await exited.wait()
            return 0

    async def spawn(*args, **kwargs):
        spawning.set()
        await allow_spawn.wait()
        return Child()

    monkeypatch.setattr(upload.asyncio, "create_subprocess_exec", spawn)
    request = asyncio.create_task(upload.trigger_login("alice"))
    try:
        await asyncio.wait_for(spawning.wait(), 1)
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
        with pytest.raises(HTTPException) as duplicate:
            await upload.trigger_login("alice")
        assert duplicate.value.status_code == 409
    finally:
        allow_spawn.set()
        exited.set()
        await asyncio.gather(*list(upload._login_tasks.values()), return_exceptions=True)


@pytest.mark.asyncio
async def test_spawn_failure_releases_account_for_retry(monkeypatch):
    monkeypatch.setattr(upload, "_login_tasks", {})
    monkeypatch.setattr(upload, "require_upload_runtime", lambda: None)
    attempts = 0

    class Child:
        pid = 42

        async def wait(self):
            return 0

    async def spawn(*args, **kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise OSError("no executable")
        return Child()

    monkeypatch.setattr(upload.asyncio, "create_subprocess_exec", spawn)
    with pytest.raises(HTTPException) as failure:
        await upload.trigger_login("alice")
    assert failure.value.status_code == 500
    assert (await upload.trigger_login("alice"))["pid"] == 42
    await asyncio.gather(*list(upload._login_tasks.values()), return_exceptions=True)
