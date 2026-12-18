"""Reconnects subscribe to existing work instead of launching another pipeline."""
import asyncio
import json

import pytest
from fastapi import WebSocketDisconnect
from routers import captions, recreate


class Socket:
    def __init__(self):
        self.messages = asyncio.Queue()
        self.sent = []

    async def accept(self):
        pass

    async def receive_text(self):
        message = await self.messages.get()
        if message is None:
            raise WebSocketDisconnect()
        return json.dumps(message)

    async def send_text(self, message):
        self.sent.append(json.loads(message))


@pytest.mark.parametrize('module,handler,payload', [
    (captions, captions.websocket_scrape, {'profile_url': '@test'}),
    (recreate, recreate.websocket_recreate, {'video_url': 'https://93.184.216.34/video'}),
])
@pytest.mark.parametrize('outcome', ['complete', 'error', 'cancel'])
async def test_reconnect_guard_and_ping(monkeypatch, tmp_path, module, handler, payload, outcome):
    monkeypatch.setattr(recreate, '_safe_recreate_job_dir', lambda *args: tmp_path)
    monkeypatch.setattr(module, '_running_jobs', {})
    monkeypatch.setattr(module, '_ws_clients', {})
    calls = []
    release = asyncio.Event()

    async def pipeline(*args):
        calls.append(args)
        await release.wait()
        if outcome == 'error':
            raise RuntimeError('pipeline failed')

    monkeypatch.setattr(module, '_run_pipeline', pipeline)
    first, second = Socket(), Socket()
    start = {'action': 'start', **payload}
    connection = asyncio.create_task(handler(first, 'job'))
    await first.messages.put(start)
    await first.messages.put(start)
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert len(calls) == 1
    task = module._running_jobs['job']
    await first.messages.put(None)
    await connection
    assert not task.done()

    connection = asyncio.create_task(handler(second, 'job'))
    await second.messages.put(start)
    await second.messages.put({'action': 'ping'})
    await asyncio.sleep(0)
    assert len(calls) == 1
    assert second.sent == [{'event': 'pong'}]
    assert second in module._ws_clients['job']

    if outcome == 'cancel':
        task.cancel()
    else:
        release.set()
    await asyncio.gather(task, return_exceptions=True)
    await asyncio.sleep(0)
    assert 'job' not in module._running_jobs

    release.set()
    # Terminal tasks release the claim, allowing an intentional new start.
    await second.messages.put(start)
    await asyncio.sleep(0)
    replacement = module._running_jobs['job']
    await asyncio.gather(replacement, return_exceptions=True)
    assert len(calls) == 2
    await second.messages.put(None)
    await connection
