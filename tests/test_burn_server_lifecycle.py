"""Local port-8002 subprocess ownership; no ffmpeg or credentials required."""

import asyncio
import base64
from pathlib import Path

import pytest

import burn_server
from routers.projects import _symlink_files


class FakeProcess:
    def __init__(
        self, overlay, *, blocked=False, returncode=0, kill_race=False, completion_race=False
    ):
        self.overlay = overlay
        self.blocked = blocked
        self.exit_code = returncode
        self.kill_race = kill_race
        self.returncode = None
        self.finished = asyncio.Event() if completion_race else None
        self.started = asyncio.Event()
        self.calls = []

    async def communicate(self):
        assert self.overlay.exists(), "overlay removed before child was reaped"
        self.calls.append("communicate")
        self.started.set()
        if self.finished is not None:
            await self.finished.wait()
        if self.blocked:
            await asyncio.Future()
        self.returncode = self.exit_code
        self.calls.append("reaped")
        return b"", b"fake render failed"

    def kill(self):
        assert self.overlay.exists()
        self.calls.append("kill")
        self.blocked = False
        self.exit_code = -9
        if self.kill_race:
            raise ProcessLookupError


@pytest.fixture
def renderer(monkeypatch, tmp_path):
    # Keep every temporary overlay inside this test's private directory.
    monkeypatch.setattr(burn_server.tempfile, "tempdir", str(tmp_path))
    processes = []
    overlays = []
    outputs = []
    output = tmp_path / "burned_000.mp4"

    def setup(**options):
        async def launch(*cmd, **kwargs):
            overlay = Path(cmd[cmd.index("-i") + 3])
            assert overlay.read_bytes() == b"fake png"
            overlays.append(overlay)
            staged = Path(cmd[-1])
            outputs.append(staged)
            assert staged.parent == output.parent
            assert not staged.name.startswith("burned_")
            assert not output.exists()
            assert cmd[-3:-1] == ("-f", "mp4")
            staged.write_bytes(b"rendered clip")
            imported = tmp_path / "imported"
            imported.mkdir(exist_ok=True)
            assert _symlink_files(tmp_path, imported, {".mp4", ".mov", ".webm"}) == []
            assert not list(imported.iterdir())
            if options.pop("launch_failure", False):
                raise OSError("fake launch failure")
            proc = FakeProcess(overlay, **options)
            processes.append(proc)
            return proc

        monkeypatch.setattr(burn_server.asyncio, "create_subprocess_exec", launch)
        return burn_server.burn_video(
            "input.mp4", base64.b64encode(b"fake png").decode(), str(output)
        )

    yield setup, processes, overlays
    assert overlays
    assert all(not overlay.exists() for overlay in overlays)
    assert not list(tmp_path.glob("*.png"))
    assert all(not staged.exists() for staged in outputs)
    if output.exists():
        assert processes[0].returncode == 0
        assert output.read_bytes() == b"rendered clip"


@pytest.mark.parametrize("kill_race", [False, True])
async def test_cancellation_kills_and_reaps_before_overlay_cleanup(renderer, kill_race):
    setup, processes, _ = renderer
    task = asyncio.create_task(setup(blocked=True, kill_race=kill_race))
    try:
        # Synchronize on communicate, rather than guessing when the child started.
        async def started():
            while not processes:
                await asyncio.sleep(0)
            await processes[0].started.wait()

        await asyncio.wait_for(started(), timeout=1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=1)
        assert processes[0].calls == ["communicate", "kill", "communicate", "reaped"]
        assert processes[0].returncode == -9
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize("kill_race", [False, True])
async def test_deadline_kills_and_reaps_before_overlay_cleanup(
    renderer, monkeypatch, kill_race
):
    setup, processes, _ = renderer
    monkeypatch.setattr(burn_server, "_BURN_TIMEOUT_SECONDS", 0.01)
    with pytest.raises(
        asyncio.TimeoutError, match="Burn render exceeded 0.01-second deadline"
    ):
        await asyncio.wait_for(setup(blocked=True, kill_race=kill_race), timeout=1)
    assert processes[0].calls == ["communicate", "kill", "communicate", "reaped"]
    assert processes[0].returncode == -9


async def test_nonzero_exit_cleans_overlay(renderer):
    setup, processes, _ = renderer
    with pytest.raises(RuntimeError, match="fake render failed"):
        await setup(returncode=1)
    assert processes[0].calls == ["communicate", "reaped"]


async def test_launch_failure_cleans_overlay(renderer):
    setup, processes, _ = renderer
    with pytest.raises(OSError, match="fake launch failure"):
        await setup(launch_failure=True)
    assert processes == []


async def test_success_returns_output_and_cleans_overlay(renderer, tmp_path):
    setup, processes, _ = renderer
    assert await setup() == str(tmp_path / "burned_000.mp4")
    assert processes[0].calls == ["communicate", "reaped"]


async def test_cancellation_at_communication_completion_is_preserved(renderer, tmp_path):
    setup, processes, _ = renderer
    task = asyncio.create_task(setup(completion_race=True))
    try:
        async def started():
            while not processes:
                await asyncio.sleep(0)
            await processes[0].started.wait()

        await asyncio.wait_for(started(), timeout=1)
        # Make communication ready and cancel before either task resumes. With
        # wait_for's separate child task, completion can swallow this cancel.
        processes[0].finished.set()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=1)
        assert processes[0].calls == ["communicate", "kill", "communicate", "reaped"]
        assert not (tmp_path / "burned_000.mp4").exists()
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
