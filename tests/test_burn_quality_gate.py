"""Quality gate for Content Lab burn server — the three 2026-08-05 proven cases.

1. Long + female-voiced caption fails (52 words / "to my man" class)
2. Oversized overlay fails (≈80% wide, ≈59% tall — v1 disaster)
3. contentlab-v4 overlay + short neutral caption passes
"""

from __future__ import annotations

import base64
import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

import burn_server
from burn_quality_gate import (
    ALPHA_THRESHOLD,
    MALE_PERSONA_BLOCKED,
    caption_reasons,
    overlay_geometry_reasons,
    run_quality_check,
)
from services.caption_render import CaptionRenderRequestV2, picture_frame_rows, render_caption_overlay


def _png_b64(img: Image.Image) -> str:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def v4_overlay() -> str:
    """Approved burned_003-shaped ink: ~55% column, vertically mid-upper."""
    img = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    # 55% of 1080 ≈ 594px wide, centered; y around 47% with modest height
    left = int(1080 * 0.225)
    right = int(1080 * 0.775)
    top = int(1920 * 0.40)
    bottom = int(1920 * 0.54)
    draw.rectangle([left, top, right, bottom], fill=(255, 255, 255, 255))
    return _png_b64(img)


def disaster_overlay() -> str:
    """v1 disaster: ~80% wide, ~59% tall."""
    img = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    left = int(1080 * 0.10)
    right = int(1080 * 0.90)
    top = int(1920 * 0.20)
    bottom = int(1920 * 0.79)
    draw.rectangle([left, top, right, bottom], fill=(255, 255, 255, 255))
    return _png_b64(img)


def typed_top_left_overlay() -> str:
    """Ink aligned to the typed top/left CaptionStyle anchors."""
    img = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rectangle([108, 240, 430, 350], fill=(255, 255, 255, 255))
    return _png_b64(img)


LONG_VOICE_CAPTION = (
    "to my man who always knows exactly what to say when the night gets quiet "
    "and the road feels longer than it should and every mile reminds me that "
    "a girl who waited through every storm still believes we make it home "
    "together no matter how far we drive tonight under these lights"
)


def test_long_voice_caption_fails():
    assert len(LONG_VOICE_CAPTION.split()) >= 52
    result = run_quality_check(
        LONG_VOICE_CAPTION, persona="male", overlay_png=v4_overlay()
    )
    assert result["ok"] is False
    joined = " ".join(result["reasons"])
    assert "caption_too_long" not in joined
    assert "persona_voice" in joined


def test_oversized_overlay_fails():
    result = run_quality_check(
        "good at leaving", persona="male", overlay_png=disaster_overlay()
    )
    assert result["ok"] is False
    joined = " ".join(result["reasons"])
    assert "width:" in joined
    assert "height:" in joined


def test_v4_overlay_passes():
    result = run_quality_check(
        "good at leaving", persona="male", overlay_png=v4_overlay()
    )
    assert result["ok"] is True
    assert result["reasons"] == []


def test_typed_style_uses_its_declared_alignment_and_position():
    style = {
        "font": "TikTokSans16pt-Bold.ttf",
        "size_pt": 32.0,
        "color": "#ffffff",
        "outline": "#000000",
        "position": "top",
        "align": "left",
        "case": "as_written",
        "background": "none",
        "offset_pct": 0.0,
        "line_balance": 0,
    }
    result = run_quality_check(
        "top placement",
        persona="male",
        overlay_png=typed_top_left_overlay(),
        caption_style=style,
    )
    assert result["ok"] is True
    assert result["reasons"] == []

    mismatch = run_quality_check(
        "top placement",
        persona="male",
        overlay_png=typed_top_left_overlay(),
        caption_style={**style, "position": "bottom"},
    )
    assert mismatch["ok"] is False
    assert any("typed_position" in reason for reason in mismatch["reasons"])


@pytest.mark.parametrize("frame", ["9:16", "16:9", "4:3", "1:1", "3:4"])
@pytest.mark.parametrize("position", ["top", "middle", "bottom"])
def test_quality_check_accepts_actual_frame_relative_caption(frame, position):
    request = CaptionRenderRequestV2.model_validate({
        "schema": "content-lab.caption-render-request.v2",
        "picture_frame": frame,
        "caption": "a fitting caption",
        "style": {
            "font": "TikTokSans16pt-Bold.ttf", "size_pt": 32.0,
            "color": "#ffffff", "outline": "#000000", "position": position,
            "align": "center", "offset_pct": 0.0, "line_balance": 0,
        },
    })
    overlay = render_caption_overlay(request, font_dir=Path(__file__).parents[1] / "fonts",
                                     fit_rows=picture_frame_rows(frame))
    result = run_quality_check("a fitting caption", overlay_png=overlay.overlay.base64,
                               caption_style=overlay.plan.effective_style.model_dump(),
                               picture_frame=frame)
    assert result["ok"] is True
    assert result["reasons"] == []


@pytest.mark.parametrize("frame", ["2:1", [], {}])
def test_quality_check_rejects_invalid_frame(frame):
    result = run_quality_check("a caption", overlay_png=v4_overlay(), picture_frame=frame)
    assert result["ok"] is False
    assert "picture_frame_invalid" in result["reasons"]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(burn_server, "VIDEO_DIR", tmp_path / "video")
    monkeypatch.setattr(burn_server, "CAPTION_DIR", tmp_path / "captions")
    monkeypatch.setattr(burn_server, "BURN_DIR", tmp_path / "burn")
    (tmp_path / "video").mkdir()
    (tmp_path / "captions").mkdir()
    (tmp_path / "burn").mkdir()
    return TestClient(burn_server.app)


def test_health_ok(client):
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"ok": True}


def test_quality_check_endpoint_rejects_long_voice(client):
    res = client.post(
        "/api/quality-check",
        json={
            "caption": LONG_VOICE_CAPTION,
            "persona": "male",
            "overlayPng": v4_overlay(),
        },
    )
    assert res.status_code == 422
    body = res.json()
    assert body["ok"] is False
    assert any("persona_voice" in r for r in body["reasons"])
    assert not any("caption_too_long" in r for r in body["reasons"])


def test_quality_check_endpoint_rejects_disaster_overlay(client):
    res = client.post(
        "/api/quality-check",
        json={
            "caption": "good at leaving",
            "persona": "male",
            "overlayPng": disaster_overlay(),
        },
    )
    assert res.status_code == 422
    assert res.json()["ok"] is False


def test_quality_check_endpoint_passes_v4(client):
    res = client.post(
        "/api/quality-check",
        json={
            "caption": "good at leaving",
            "persona": "male",
            "overlayPng": v4_overlay(),
        },
    )
    assert res.status_code == 200
    assert res.json()["ok"] is True


def test_quality_check_never_honours_force(client):
    """Standalone route must not accept force — rail builds cannot bypass."""
    res = client.post(
        "/api/quality-check",
        json={
            "caption": LONG_VOICE_CAPTION,
            "persona": "male",
            "overlayPng": v4_overlay(),
            "force": True,
        },
    )
    assert res.status_code == 422
    assert res.json()["ok"] is False


def test_long_caption_with_fitting_overlay_is_accepted():
    caption = " ".join(["keep these words"] * 20)
    result = run_quality_check(caption, persona="male", overlay_png=v4_overlay())
    assert result["ok"] is True
    assert result["caption_words"] == 60


def test_quality_check_endpoint_accepts_long_caption(client):
    res = client.post("/api/quality-check", json={
        "caption": " ".join(["keep these words"] * 20),
        "persona": "male", "overlayPng": v4_overlay(),
    })
    assert res.status_code == 200
    assert res.json()["ok"] is True


# ── burn_quality_gate fail-closed branches ───────────────────────────


def _box_overlay(box, *, size=(1080, 1920), alpha=255) -> str:
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(img).rectangle(list(box), fill=(255, 255, 255, alpha))
    return _png_b64(img)


TYPED_CENTER_TOP = {
    "font": "TikTokSans16pt-Bold.ttf",
    "size_pt": 32.0,
    "color": "#ffffff",
    "outline": "#000000",
    "position": "top",
    "align": "center",
    "case": "as_written",
    "background": "none",
    "offset_pct": 0.0,
    "line_balance": 0,
}


@pytest.mark.parametrize("overlay", [None, ""])
def test_missing_overlay_is_refused(overlay):
    assert overlay_geometry_reasons(overlay) == ["overlay_missing"]
    result = run_quality_check("fine caption", overlay_png=overlay)
    assert result["ok"] is False
    assert result["reasons"] == ["overlay_missing"]


@pytest.mark.parametrize(
    "payload",
    [
        "abc",  # bad base64 padding
        base64.b64encode(b"definitely not an image").decode("ascii"),
        "!!!!",  # no decodable bytes at all
    ],
)
def test_undecodable_overlay_is_refused(payload):
    reasons = overlay_geometry_reasons(payload)
    assert len(reasons) == 1
    assert reasons[0].startswith("overlay_decode_failed:")
    assert run_quality_check("fine caption", overlay_png=payload)["ok"] is False


def test_data_url_prefix_is_stripped():
    prefixed = "data:image/png;base64," + v4_overlay()
    assert overlay_geometry_reasons(prefixed) == []
    # A prefix with surrounding whitespace is still recognised.
    assert overlay_geometry_reasons("  " + prefixed) == []


def test_blank_overlay_has_no_ink():
    blank = _png_b64(Image.new("RGBA", (1080, 1920), (0, 0, 0, 0)))
    assert overlay_geometry_reasons(blank) == ["overlay_no_ink"]


def test_alpha_threshold_boundary():
    box = (243, 770, 837, 1036)
    assert ALPHA_THRESHOLD == 8
    assert overlay_geometry_reasons(_box_overlay(box, alpha=ALPHA_THRESHOLD)) == ["overlay_no_ink"]
    assert overlay_geometry_reasons(_box_overlay(box, alpha=ALPHA_THRESHOLD + 1)) == []


def test_left_side_margin_is_refused():
    reasons = overlay_geometry_reasons(_box_overlay((20, 800, 600, 1000)))
    assert any(r.startswith("side_margin_left:") for r in reasons)
    assert not any(r.startswith("side_margin_right:") for r in reasons)


def test_right_side_margin_is_refused():
    reasons = overlay_geometry_reasons(_box_overlay((480, 800, 1060, 1000)))
    assert any(r.startswith("side_margin_right:") for r in reasons)
    assert not any(r.startswith("side_margin_left:") for r in reasons)


def test_side_margin_boundary_at_four_percent():
    assert overlay_geometry_reasons(_box_overlay((244, 800, 835, 1000))) == []
    reasons = overlay_geometry_reasons(_box_overlay((43, 800, 700, 1000)))
    assert any(r.startswith("side_margin_left:") for r in reasons)


def test_legacy_off_center_overlay_is_refused():
    reasons = overlay_geometry_reasons(_box_overlay((200, 800, 500, 1000)))
    assert any(r.startswith("not_centered:") for r in reasons)
    assert not any(r.startswith("side_margin") for r in reasons)


@pytest.mark.parametrize("box", [(300, 100, 780, 300), (300, 1300, 780, 1500)])
def test_legacy_vertical_center_out_of_band_is_refused(box):
    reasons = overlay_geometry_reasons(_box_overlay(box))
    assert any(r.startswith("vertical_center:") for r in reasons)
    assert not any(r.startswith("not_centered:") for r in reasons)


def test_typed_style_rejects_non_canvas_image_as_outside_area():
    small = _box_overlay((135, 100, 405, 180), size=(540, 960))
    reasons = overlay_geometry_reasons(small, TYPED_CENTER_TOP)
    assert any(r.startswith("outside_area:") for r in reasons)


def test_typed_style_rejects_ink_outside_the_picture_area():
    wide = _box_overlay((10, 250, 1069, 330))
    reasons = overlay_geometry_reasons(wide, TYPED_CENTER_TOP)
    assert any(r.startswith("outside_area:") for r in reasons)


def test_non_male_persona_permits_male_blocked_phrases():
    for phrase in MALE_PERSONA_BLOCKED:
        caption = f"say {phrase}hello"
        assert caption_reasons(caption, "male"), phrase
        assert caption_reasons(caption, "female") == [], phrase
    assert run_quality_check("to my man", persona="female", overlay_png=v4_overlay())["ok"] is True


def test_empty_persona_defaults_to_male():
    assert caption_reasons("to my man", "") == ["persona_voice:to my man"]
    result = run_quality_check("to my man", persona="", overlay_png=v4_overlay())
    assert result["ok"] is False
    assert result["persona"] == "male"


def test_overlay_not_required_without_overlay_passes():
    result = run_quality_check("fine caption", overlay_png=None, require_overlay=False)
    assert result == {"ok": True, "reasons": [], "caption_words": 2, "persona": "male"}


def test_overlay_not_required_still_checks_a_supplied_overlay():
    result = run_quality_check(
        "fine caption", overlay_png=disaster_overlay(), require_overlay=False
    )
    assert result["ok"] is False


def test_overlay_not_required_still_checks_the_caption():
    result = run_quality_check("my husband", overlay_png=None, require_overlay=False)
    assert result["ok"] is False
    assert result["reasons"] == ["persona_voice:my husband"]


# ── burn_server /api/quality-check and caption-render/v1 ─────────────


def test_quality_check_endpoint_rejects_invalid_caption_style(client):
    res = client.post(
        "/api/quality-check",
        json={
            "caption": "good at leaving",
            "overlayPng": v4_overlay(),
            "captionStyle": {"font": "x.ttf", "size_pt": "huge"},
        },
    )
    assert res.status_code == 422
    assert res.json() == {"ok": False, "reasons": ["caption_style_invalid"]}


def test_quality_check_endpoint_accepts_valid_style_and_picture_frame(client):
    frame = "16:9"
    request = CaptionRenderRequestV2.model_validate({
        "schema": "content-lab.caption-render-request.v2",
        "picture_frame": frame,
        "caption": "a fitting caption",
        "style": TYPED_CENTER_TOP,
    })
    rendered = render_caption_overlay(
        request, font_dir=Path(__file__).parents[1] / "fonts",
        fit_rows=picture_frame_rows(frame),
    )
    res = client.post(
        "/api/quality-check",
        json={
            "caption": "a fitting caption",
            "overlayPng": rendered.overlay.base64,
            "captionStyle": rendered.plan.effective_style.model_dump(),
            "picture_frame": frame,
        },
    )
    assert res.status_code == 200
    assert res.json()["ok"] is True
    assert res.json()["reasons"] == []


def test_quality_check_endpoint_forwards_style_and_picture_frame(client, monkeypatch):
    seen = {}

    def fake(**kwargs):
        seen.update(kwargs)
        return {"ok": True, "reasons": [], "caption_words": 1, "persona": "female"}

    monkeypatch.setattr(burn_server, "run_quality_check", fake)
    res = client.post(
        "/api/quality-check",
        json={
            "caption": "hi",
            "persona": "female",
            "overlayPng": "OVERLAY",
            "captionStyle": TYPED_CENTER_TOP,
            "picture_frame": "4:3",
        },
    )
    assert res.status_code == 200
    assert seen["picture_frame"] == "4:3"
    assert seen["persona"] == "female"
    assert seen["overlay_png"] == "OVERLAY"
    assert seen["require_overlay"] is True
    assert seen["caption_style"]["position"] == "top"
    assert seen["caption_style"]["align"] == "center"


def test_quality_check_endpoint_rejects_invalid_picture_frame(client):
    res = client.post(
        "/api/quality-check",
        json={"caption": "hi", "overlayPng": v4_overlay(), "picture_frame": "2:1"},
    )
    assert res.status_code == 422
    assert "picture_frame_invalid" in res.json()["reasons"]


def test_quality_check_endpoint_without_overlay_is_refused(client):
    res = client.post("/api/quality-check", json={"caption": "hi"})
    assert res.status_code == 422
    assert res.json()["reasons"] == ["overlay_missing"]


def test_burn_server_v1_refuses_frame_aware_fitting(client):
    payload = {
        "schema": "content-lab.caption-render-request.v1",
        "caption": "this line is much too wide",
        "style": {
            "font": "TikTokSans16pt-Bold.ttf", "size_pt": 96, "color": "#FFFFFF",
            "outline": "#000000", "position": "middle", "align": "center",
            "case": "as_written", "background": "none", "offset_pct": 0,
            "line_balance": 0,
        },
    }
    res = client.post("/api/burn/caption-render/v1", json=payload)
    assert res.status_code == 422
    assert res.json()["error"] == "CAPTION_FIT_REQUIRES_V2"

    payload["caption"] = "one short line"
    payload["style"]["size_pt"] = 16
    ok = client.post("/api/burn/caption-render/v1", json=payload)
    assert ok.status_code == 200
