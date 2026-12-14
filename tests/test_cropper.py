"""Tests for services.cropper.crop_to_916."""

from pathlib import Path

import pytest
from PIL import Image

from services import cropper
from services.cropper import crop_to_916

_EXIF_ORIENTATION_TAG = 0x0112


def _make_split_image(width: int = 400, height: int = 300) -> Image.Image:
    """Create an RGB image with a red left half and blue right half."""
    img = Image.new("RGB", (width, height), (0, 0, 255))
    img.paste((255, 0, 0), (0, 0, width // 2, height))
    return img


def _is_red(rgb: tuple[int, int, int]) -> bool:
    r, g, b = rgb
    return r > 200 and g < 50 and b < 50


def _is_blue(rgb: tuple[int, int, int]) -> bool:
    r, g, b = rgb
    return b > 200 and r < 50 and g < 50


def test_crop_to_916_honors_exif_orientation_6(tmp_path: Path):
    """Orientation 6 (90° CW) turns a red-left/blue-right landscape photo into red-top/blue-bottom portrait."""
    src = tmp_path / "phone_portrait.jpg"
    dst = tmp_path / "cropped.jpg"

    img = _make_split_image(400, 300)
    exif = img.getexif()
    exif[_EXIF_ORIENTATION_TAG] = 6
    img.save(src, format="JPEG", quality=95, exif=exif)

    result = crop_to_916(src, dst)

    assert result == dst
    with Image.open(dst) as out:
        assert out.size == (1080, 1920)
        assert out.getexif().get(_EXIF_ORIENTATION_TAG) in (None, 1)
        # Across the full width of the top half, pixels must be red; bottom half must be blue.
        assert _is_red(out.getpixel((200, 480)))
        assert _is_red(out.getpixel((540, 480)))
        assert _is_red(out.getpixel((880, 480)))
        assert _is_blue(out.getpixel((200, 1440)))
        assert _is_blue(out.getpixel((540, 1440)))
        assert _is_blue(out.getpixel((880, 1440)))


def test_crop_to_916_honors_exif_orientation_8(tmp_path: Path):
    """Orientation 8 (90° CCW) turns red-left/blue-right into blue-top/red-bottom portrait."""
    src = tmp_path / "phone_portrait_ccw.jpg"
    dst = tmp_path / "cropped_ccw.jpg"

    img = _make_split_image(400, 300)
    exif = img.getexif()
    exif[_EXIF_ORIENTATION_TAG] = 8
    img.save(src, format="JPEG", quality=95, exif=exif)

    crop_to_916(src, dst)

    with Image.open(dst) as out:
        assert out.size == (1080, 1920)
        assert _is_blue(out.getpixel((540, 480)))
        assert _is_red(out.getpixel((540, 1440)))


@pytest.mark.parametrize(
    ("mode", "ext"),
    [
        ("RGBA", ".jpg"),
        ("RGBA", ".jpeg"),
        ("P", ".jpg"),
    ],
)
def test_crop_to_916_converts_non_jpeg_modes_to_rgb(tmp_path: Path, mode: str, ext: str):
    """RGBA and palette images saved with a JPEG extension convert cleanly to RGB."""
    src = tmp_path / f"input_{mode}.png"
    dst = tmp_path / f"output_{mode}{ext}"

    if mode == "RGBA":
        img = Image.new("RGBA", (400, 300), (220, 40, 40, 128))
    else:
        img = Image.new("RGB", (400, 300), (220, 40, 40)).convert("P")
    img.save(src, format="PNG")

    result = crop_to_916(src, dst)

    assert result == dst
    with Image.open(dst) as out:
        assert out.format == "JPEG"
        assert out.mode == "RGB"
        assert out.size == (1080, 1920)
        r, g, b = out.getpixel((540, 960))
        assert r > 180 and g < 80 and b < 80


def test_crop_to_916_preserves_rgba_for_png_output(tmp_path: Path):
    """PNG output preserves alpha instead of flattening to RGB."""
    src = tmp_path / "input.png"
    dst = tmp_path / "output.png"

    Image.new("RGBA", (300, 800), (10, 200, 20, 128)).save(src, format="PNG")

    crop_to_916(src, dst)

    with Image.open(dst) as out:
        assert out.format == "PNG"
        assert out.mode == "RGBA"
        assert out.size == (1080, 1920)


def test_crop_to_916_closes_opened_image_handle(tmp_path: Path, monkeypatch):
    """The opened file descriptor is closed via context manager on both success and error."""
    src = tmp_path / "source.jpg"
    dst = tmp_path / "cropped.jpg"
    _make_split_image(400, 300).save(src, format="JPEG")

    fps = []
    real_open = cropper.Image.open

    def tracking_open(*args, **kwargs):
        img = real_open(*args, **kwargs)
        assert img.fp is not None and not img.fp.closed
        fps.append(img.fp)
        return img

    monkeypatch.setattr(cropper.Image, "open", tracking_open)

    crop_to_916(src, dst)
    assert len(fps) == 1
    assert fps[0].closed

    # If an error occurs before Pillow loads pixels, the `with` block must still close fp.
    def boom(_img):
        raise RuntimeError("transpose failed")

    monkeypatch.setattr(cropper.ImageOps, "exif_transpose", boom)
    with pytest.raises(RuntimeError, match="transpose failed"):
        crop_to_916(src, dst)
    assert len(fps) == 2
    assert fps[1].closed
