"""Upload admission, bounded reads, and cleanup for slideshow assets."""

import threading
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from routers import slideshow


class ChunkedUpload:
    def __init__(self, filename, content):
        self.filename = filename
        self.content = content
        self.read_sizes = []

    async def read(self, size=-1):
        # Reject unbounded reads so this test catches a regression to read().
        assert size > 0
        self.read_sizes.append(size)
        chunk, self.content = self.content[:size], self.content[size:]
        return chunk


class FailingUpload(ChunkedUpload):
    async def read(self, size=-1):
        if self.read_sizes:
            raise OSError("upload interrupted")
        return await super().read(size)


@pytest.fixture
def upload_dir(tmp_path):
    path = tmp_path / "uploads"
    path.mkdir()
    return path


@pytest.mark.asyncio
async def test_images_stream_at_limit_and_crop_off_event_loop(upload_dir, monkeypatch):
    monkeypatch.setattr(slideshow, "get_project_slideshow_images_dir", lambda _: upload_dir)
    monkeypatch.setattr(slideshow, "_MAX_IMAGE_UPLOAD_BYTES", 8)
    monkeypatch.setattr(slideshow, "_UPLOAD_CHUNK_BYTES", 3)
    event_loop_thread = threading.get_ident()
    crop_threads = []

    def crop(raw, output):
        crop_threads.append(threading.get_ident())
        assert raw.read_bytes() == b"12345678"
        output.write_bytes(b"cropped")

    monkeypatch.setattr(slideshow, "crop_to_916", crop)
    upload = ChunkedUpload("image.jpg", b"12345678")
    result = await slideshow.upload_images(project="p", files=[upload])

    assert result["saved"] == 1
    assert upload.read_sizes == [3, 3, 3, 3]
    assert crop_threads and crop_threads[0] != event_loop_thread
    assert [p.read_bytes() for p in upload_dir.iterdir()] == [b"cropped"]


@pytest.mark.asyncio
async def test_oversize_image_rejects_request_and_cleans_staged_files(upload_dir, monkeypatch):
    monkeypatch.setattr(slideshow, "get_project_slideshow_images_dir", lambda _: upload_dir)
    monkeypatch.setattr(slideshow, "_MAX_IMAGE_UPLOAD_BYTES", 4)
    monkeypatch.setattr(slideshow, "_UPLOAD_CHUNK_BYTES", 2)
    crops = []
    monkeypatch.setattr(slideshow, "crop_to_916", lambda *args: crops.append(args))
    uploads = [ChunkedUpload("a.jpg", b"1234"), ChunkedUpload("b.jpg", b"12345")]

    with pytest.raises(slideshow.HTTPException) as exc:
        await slideshow.upload_images(project="p", files=uploads)

    assert exc.value.status_code == 413
    assert all(upload.read_sizes and set(upload.read_sizes) == {2} for upload in uploads)
    assert not crops
    assert not list(upload_dir.iterdir())


@pytest.mark.asyncio
async def test_image_file_count_limit_rejects_before_reads(upload_dir, monkeypatch):
    monkeypatch.setattr(slideshow, "get_project_slideshow_images_dir", lambda _: upload_dir)
    monkeypatch.setattr(slideshow, "_MAX_IMAGE_FILES", 2)
    uploads = [ChunkedUpload(f"{n}.jpg", b"data") for n in range(3)]

    with pytest.raises(slideshow.HTTPException) as exc:
        await slideshow.upload_images(project="p", files=uploads)

    assert exc.value.status_code == 413
    assert all(not upload.read_sizes for upload in uploads)
    assert not list(upload_dir.iterdir())


@pytest.mark.asyncio
async def test_audio_streams_at_limit_and_removes_oversize_partial(upload_dir, monkeypatch):
    monkeypatch.setattr(slideshow, "get_project_slideshow_audio_dir", lambda _: upload_dir)
    monkeypatch.setattr(slideshow, "_MAX_AUDIO_UPLOAD_BYTES", 4)
    monkeypatch.setattr(slideshow, "_UPLOAD_CHUNK_BYTES", 2)
    exact = ChunkedUpload("song.mp3", b"1234")
    result = await slideshow.upload_audio(project="p", file=exact)

    assert (upload_dir / result["name"]).read_bytes() == b"1234"
    assert exact.read_sizes == [2, 2, 2]

    too_large = ChunkedUpload("large.mp3", b"12345")
    with pytest.raises(slideshow.HTTPException) as exc:
        await slideshow.upload_audio(project="p", file=too_large)

    assert exc.value.status_code == 413
    assert too_large.read_sizes == [2, 2, 2]
    assert list(upload_dir.iterdir()) == [upload_dir / result["name"]]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["image", "audio"])
async def test_read_failure_cleans_partial_and_preserves_existing_file(
    upload_dir, monkeypatch, kind
):
    monkeypatch.setattr(slideshow, "get_project_slideshow_images_dir", lambda _: upload_dir)
    monkeypatch.setattr(slideshow, "get_project_slideshow_audio_dir", lambda _: upload_dir)
    monkeypatch.setattr(slideshow, "_UPLOAD_CHUNK_BYTES", 2)
    existing = upload_dir / "existing.jpg"
    existing.write_bytes(b"keep")
    upload = FailingUpload("new.jpg" if kind == "image" else "new.mp3", b"1234")

    with pytest.raises(OSError, match="upload interrupted"):
        if kind == "image":
            await slideshow.upload_images(project="p", files=[upload])
        else:
            await slideshow.upload_audio(project="p", file=upload)

    assert list(upload_dir.iterdir()) == [existing]
    assert existing.read_bytes() == b"keep"


@pytest.mark.asyncio
async def test_audio_filename_collision_does_not_replace_existing_file(upload_dir, monkeypatch):
    monkeypatch.setattr(slideshow, "get_project_slideshow_audio_dir", lambda _: upload_dir)
    monkeypatch.setattr(slideshow.uuid, "uuid4", lambda: SimpleNamespace(hex="a" * 32))
    existing = upload_dir / "aaaaaaaaaaaa.mp3"
    existing.write_bytes(b"keep")

    with pytest.raises(FileExistsError):
        await slideshow.upload_audio(project="p", file=ChunkedUpload("new.mp3", b"new"))

    assert existing.read_bytes() == b"keep"


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint,field,filename", [
    ("/upload", "files", "image.jpg"),
    ("/audio/upload", "file", "song.mp3"),
])
async def test_oversize_upload_returns_http_413(
    upload_dir, monkeypatch, endpoint, field, filename
):
    monkeypatch.setattr(slideshow, "get_project_slideshow_images_dir", lambda _: upload_dir)
    monkeypatch.setattr(slideshow, "get_project_slideshow_audio_dir", lambda _: upload_dir)
    monkeypatch.setattr(slideshow, "_MAX_IMAGE_UPLOAD_BYTES", 4)
    monkeypatch.setattr(slideshow, "_MAX_AUDIO_UPLOAD_BYTES", 4)
    app = FastAPI()
    app.include_router(slideshow.router)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            endpoint, data={"project": "p"}, files={field: (filename, b"12345")}
        )

    assert response.status_code == 413
    assert not list(upload_dir.iterdir())
