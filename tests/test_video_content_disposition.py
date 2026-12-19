"""Attachment Content-Disposition guards in routers/video.py.

PR #639 gave the burn zip download an ASCII/RFC 5987 guard; #737 moved it to
`services.content_disposition` and applied it to the five video-router
attachment responses. These tests pin the same latin-1 failure mode there.
"""

import re
from urllib.parse import unquote

from services.content_disposition import (
    _DISPOSITION_MAX_STEM_CHARS,
    ascii_attachment_name,
    attachment_content_disposition,
    fold_ascii,
)
from routers import video as video_router


def _download_all(job_id: str, sync_client):
    return sync_client.get(f"/api/video/jobs/{job_id}/download-all")


def test_download_all_ascii_job_id_keeps_exact_name(sync_client):
    video_router.jobs.clear()
    video_router.jobs["vid-job1"] = {
        "project": "cd-proj",
        "videos": [{"status": "done", "file": "a.mp4"}],
    }
    resp = _download_all("vid-job1", sync_client)
    assert resp.status_code == 200
    disposition = resp.headers["content-disposition"]
    assert disposition == 'attachment; filename="videolab_vid-job1.zip"'


def test_download_all_unicode_job_id_is_latin1_safe(sync_client):
    """A job id carrying non-ASCII must still answer with an ASCII header.

    Starlette encodes header values as latin-1, so this request 500s with
    UnicodeEncodeError before the guard existed.
    """
    video_router.jobs.clear()
    video_router.jobs["clé"] = {
        "project": "cd-proj",
        "videos": [{"status": "done", "file": "a.mp4"}],
    }
    resp = _download_all("clé", sync_client)
    assert resp.status_code == 200
    disposition = resp.headers["content-disposition"]
    assert disposition.encode("latin-1").decode("latin-1") == disposition
    assert 'filename="videolab_cle.zip"' in disposition
    assert 'filename*=UTF-8\'\'' in disposition
    encoded = disposition.split("filename*=UTF-8''", 1)[1]
    assert unquote(encoded) == "videolab_clé.zip"


def test_bulk_download_header_is_ascii_and_quoted_safe(sync_client):
    from project_manager import get_project_video_dir

    vdir = get_project_video_dir("bulk-proj")
    vdir.mkdir(parents=True, exist_ok=True)
    (vdir / "a.mp4").write_bytes(b"AAAA")
    video_router.jobs.clear()
    video_router.jobs["j1"] = {
        "project": "bulk-proj",
        "videos": [{"status": "done", "file": "a.mp4"}],
    }
    resp = sync_client.post(
        "/api/video/bulk-download",
        json={"job_ids": ["j1"], "project": "bulk-proj"},
    )
    assert resp.status_code == 200
    disposition = resp.headers["content-disposition"]
    # Exactly one quoted-string, no control characters, latin-1 legal.
    assert "\r" not in disposition and "\n" not in disposition
    assert disposition.encode("latin-1").decode("latin-1") == disposition
    assert re.fullmatch(
        r'attachment; filename="[a-z0-9 _-]+\.zip"(; filename\*=UTF-8\'\'.+)?',
        disposition,
    )


def test_color_correct_unicode_source_stem_streams_ascii_header(sync_client):
    """A clip named with non-ASCII characters must not break the CC download."""
    from project_manager import get_project_video_dir

    vdir = get_project_video_dir("cd-cc-proj")
    vdir.mkdir(parents=True, exist_ok=True)
    (vdir / "café.mp4").write_bytes(b"ORIGINAL")
    resp = sync_client.post(
        "/api/video/color-correct",
        json={"project": "cd-cc-proj", "path": "café.mp4", "color_correction": None},
    )
    assert resp.status_code == 200
    assert resp.content == b"ORIGINAL"
    disposition = resp.headers["content-disposition"]
    assert disposition.encode("latin-1").decode("latin-1") == disposition
    assert 'filename="cafe_cc.mp4"' in disposition
    assert 'filename*=UTF-8\'\'' in disposition
    encoded = disposition.split("filename*=UTF-8''", 1)[1]
    assert unquote(encoded) == "café_cc.mp4"


def test_color_correct_bulk_header_is_ascii(sync_client):
    from project_manager import get_project_video_dir

    vdir = get_project_video_dir("cd-bulk-cc")
    vdir.mkdir(parents=True, exist_ok=True)
    (vdir / "naïve clip.mp4").write_bytes(b"ORIGINAL")

    async def fake_cc(src, dst, cc, scale=None):
        with open(dst, "wb") as f:
            f.write(b"CORRECTED")

    orig = video_router.run_color_correct
    video_router.run_color_correct = fake_cc
    try:
        resp = sync_client.post(
            "/api/video/color-correct/bulk",
            json={
                "project": "cd-bulk-cc",
                "items": [{"path": "naïve clip.mp4", "color_correction": {"brightness": 5}}],
            },
        )
    finally:
        video_router.run_color_correct = orig
    assert resp.status_code == 200, resp.text
    disposition = resp.headers["content-disposition"]
    assert disposition.encode("latin-1").decode("latin-1") == disposition
    assert re.fullmatch(
        r'attachment; filename="videolab_cc_[0-9-]+_[0-9]+videos\.zip"',
        disposition,
    )


# Direct unit coverage of `services.content_disposition`. The router tests
# above only ever send short real names, so the stem bound, the fallback chain
# and the character folding are pinned here.

def _quoted_filename(disposition: str) -> str:
    match = re.search(r'filename="([^"]*)"', disposition)
    assert match, disposition
    return match.group(1)


def test_long_stem_is_truncated_to_the_header_bound():
    disposition = attachment_content_disposition("a" * 300, "fallback")
    filename = _quoted_filename(disposition)
    assert filename == "a" * _DISPOSITION_MAX_STEM_CHARS + ".zip"
    assert len(filename) == _DISPOSITION_MAX_STEM_CHARS + len(".zip")
    # The truncated ASCII stem is byte-identical to `filename`, so no extra
    # RFC 5987 parameter is emitted.
    assert "filename*=" not in disposition


def test_emoji_only_stem_and_fallback_fall_back_to_file():
    disposition = attachment_content_disposition("\U0001f600\U0001f680", "\U0001f525")
    assert 'filename="file.zip"' in disposition
    assert _quoted_filename(disposition) == "file.zip"
    assert ascii_attachment_name("\U0001f600", "\U0001f525") == "file"


def test_fold_ascii_drops_quotes_backslashes_and_control_characters():
    assert fold_ascii('he said "hi"\\ok;done\x00\x7f') == "he said hiokdone"


def test_fold_ascii_strips_newlines_and_leading_dots():
    folded = fold_ascii("..clip\r\nname..")
    assert folded == "clipname"
    assert "\n" not in folded and "\r" not in folded
