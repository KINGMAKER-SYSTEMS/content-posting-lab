"""Bounded, pre-caption visual evidence. Detection is evidence, not a perfect oracle.

Every decoded frame is decoded at native resolution and OCR'd at the configured
working long edge. GLM sees up to 16 evenly spaced native frames. Clean requires
both independent detectors and complete coverage. Missing evidence, resource
exhaustion and malformed replies fail closed.
"""
from __future__ import annotations

import base64
import csv
from concurrent.futures import ThreadPoolExecutor
from itertools import islice
import hashlib
import fcntl
import io
import json
import logging
import os
import selectors
import shutil
import signal
import subprocess
import threading
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import httpx
from PIL import Image

from services import ocr_engine

SCHEMA = "content-lab.visual-admission.v1"
MODEL = "glm-4.6v-flash"
DEFAULT_VISION_URL = "https://api.z.ai/api/paas/v4/chat/completions"
ALLOWED_VISION_URLS = {
    DEFAULT_VISION_URL,
    "https://open.bigmodel.cn/api/paas/v4/chat/completions",
}


class VisionConfigurationError(ValueError):
    pass


def _configured_vision_url():
    url = os.environ.get("CONTENT_LAB_VISION_URL", DEFAULT_VISION_URL).strip()
    if url not in ALLOWED_VISION_URLS:
        raise VisionConfigurationError("vision_url_not_allowed")
    return url


VISION_URL = _configured_vision_url()
VISION_PROVIDER = "z.ai"
VISION_FALLBACK_URL = os.environ.get(
    "CONTENT_LAB_VISION_FALLBACK_URL", "https://api.openai.com/v1/chat/completions"
).strip()
VISION_FALLBACK_MODEL = os.environ.get(
    "CONTENT_LAB_VISION_FALLBACK_MODEL", "gpt-4o-mini"
).strip()
REPLICATE_VISION_MODEL = "google/gemini-2.5-flash"
REPLICATE_VISION_URL = (
    "https://api.replicate.com/v1/models/"
    f"{REPLICATE_VISION_MODEL}/predictions"
)
REPLICATE_VISION_BATCH = 10
ALLOWED_VISION_MODELS = {MODEL, "qwen2.5vl:7b", "gpt-4o-mini"}
MAX_BYTES = 128 * 1024 * 1024
MAX_FRAMES = 600
MAX_PIXELS = 4096 * 2160
MAX_VISION_BYTES = 32 * 1024 * 1024
TIMEOUT = 420


def _ocr_long_edge() -> int:
    """Read CONTENT_LAB_OCR_LONG_EDGE without letting a typo break the import.

    0 preserves the historical native OCR default. A positive value is the OCR
    working long edge; decode and GLM inputs remain native regardless. Blank,
    unparseable (for example ``720p``) and negative values fall back to 0 with
    one warning, so a misconfigured knob never turns every visual-admission
    request into an import-time 500.
    """
    raw = os.environ.get("CONTENT_LAB_OCR_LONG_EDGE", "").strip()
    if not raw:
        return 0
    try:
        value = int(raw)
    except ValueError:
        value = -1
    if value < 0:
        logging.getLogger(__name__).warning(
            "CONTENT_LAB_OCR_LONG_EDGE=%r is not a whole number of pixels >= 0; "
            "using 0 (native OCR resolution)", raw)
        return 0
    return value


OCR_LONG_EDGE = _ocr_long_edge()
OCR_WORD_CONFIDENCE = 80
_GATE = threading.BoundedSemaphore(1)


def _lock_path() -> Path:
    return Path(tempfile.gettempdir()) / "content-lab-visual-admission.lock"


def _hash(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def _run(args, *, timeout, input=None):
    # No shell, network protocols or inherited process lifetime.
    proc = subprocess.Popen(args, stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True,
                            env={**os.environ, "OMP_THREAD_LIMIT": "1"})
    try:
        out, _ = proc.communicate(input=input, timeout=timeout)
        if proc.returncode:
            raise RuntimeError("detector_process_failed")
        return out
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()


def _probe(path, deadline):
    data = json.loads(_run(["ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe",
        "-select_streams", "v:0", "-count_frames", "-show_entries",
        "stream=width,height,nb_read_frames,duration", "-of", "json", str(path)],
        timeout=min(30, max(.1, deadline-time.monotonic()))))
    stream = data["streams"][0]
    width, height, frames = (int(stream[k]) for k in ("width", "height", "nb_read_frames"))
    if min(width, height, frames) < 1 or width * height > MAX_PIXELS or frames > MAX_FRAMES:
        raise RuntimeError("frame_budget_exceeded")
    return width, height, frames, float(stream["duration"])


def _frames(path, width, height, deadline):
    # Stream exactly one native RGB frame at a time: bounded RAM, no frame cache.
    proc = subprocess.Popen(["ffmpeg", "-v", "error", "-xerror", "-nostdin", "-threads", "1",
        "-protocol_whitelist", "file,pipe", "-noautorotate", "-i", str(path), "-map", "0:v:0",
        "-fps_mode", "passthrough", "-threads", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
    selector = selectors.DefaultSelector()
    selector.register(proc.stdout, selectors.EVENT_READ)
    try:
        while True:
            frame = bytearray()
            while len(frame) < width * height * 3:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise RuntimeError("scan_timeout")
                chunk = os.read(proc.stdout.fileno(), min(65536, width * height * 3-len(frame)))
                if not chunk:
                    if frame or proc.wait(timeout=2) != 0:
                        raise RuntimeError("incomplete_decode")
                    return
                frame.extend(chunk)
            yield bytes(frame)
    finally:
        selector.close()
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()
        proc.stdout.close()


def _recognized_words(tsv):
    """Only word-level recognition is positive evidence; layout glyphs are not."""
    rows = csv.DictReader(io.StringIO(tsv), delimiter="\t")
    if not rows.fieldnames or not {"level", "conf", "text"}.issubset(rows.fieldnames):
        raise RuntimeError("ocr_response_invalid")
    words = []
    for row in rows:
        if row["level"] != "5":
            continue
        confidence = float(row["conf"])
        text = row["text"] or ""
        if not -1 <= confidence <= 100:
            raise RuntimeError("ocr_response_invalid")
        if confidence >= OCR_WORD_CONFIDENCE and sum(char.isalnum() for char in text) >= 2:
            words.append(text)
    return " ".join(words)[:500]


def _ocr(frame, width, height, deadline, frame_budget):
    # Decode stays native; only the OCR working image may be resized.
    ocr_width, ocr_height = width, height
    if OCR_LONG_EDGE > 0 and max(width, height) > OCR_LONG_EDGE:
        scale = OCR_LONG_EDGE / max(width, height)
        ocr_width, ocr_height = round(width * scale), round(height * scale)
        frame = Image.frombytes("RGB", (width, height), frame).resize((ocr_width, ocr_height)).tobytes()
    # The cap is a share of the whole scan budget, derived from the probed frame
    # count; it is never a fixed wall-clock allowance per frame.
    pixel_ratio = (width * height) / max(1, (OCR_LONG_EDGE or max(width, height)) ** 2)
    per_frame = (TIMEOUT * 4 * pixel_ratio) / max(1, frame_budget)
    ocr_deadline = min(deadline, time.monotonic() + per_frame)
    if ocr_engine.ENGINE == "ppocr":
        # PP-OCRv6 rec is orientation-robust, so there is no 180° retry (the
        # Syzygy door records orientations [0]). recognize() runs the model
        # (and its one-time load/burn-in) inside a bounded worker, so a hung
        # inference fails closed at both the per-frame and whole-scan deadlines
        # and frees the single scanner gate.
        return ocr_engine.recognize(frame, ocr_width, ocr_height, deadline=ocr_deadline)
    # PSM12 orientation detection can misread upside-down words at low confidence.
    # Retry the opposite orientation before calling the frame OCR-clean. Both
    # subprocesses share the original per-frame and whole-scan deadlines.
    for rotation in (0, 180):
        pixels = frame if rotation == 0 else Image.frombytes(
            "RGB", (ocr_width, ocr_height), frame
        ).transpose(Image.Transpose.ROTATE_180).tobytes()
        ppm = f"P6\n{ocr_width} {ocr_height}\n255\n".encode() + pixels
        remaining = ocr_deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError("scan_timeout")
        tsv = _run(["tesseract", "stdin", "stdout", "--psm", "12", "-l", "eng", "tsv"],
                   input=ppm, timeout=remaining).decode("utf-8", "strict")
        text = _recognized_words(tsv)
        if text:
            return text
    return ""


def _scanned_frames(path, width, height, deadline, expected):
    frames = _frames(path, width, height, deadline)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            number = 0
            while batch := list(islice(frames, 2)):
                pending = [pool.submit(_ocr, frame, width, height, deadline, expected) for frame in batch]
                for frame, result in zip(batch, pending):
                    yield number, frame, result.result()
                    number += 1
    finally:
        frames.close() if hasattr(frames, "close") else None


class VisionUnavailable(RuntimeError):
    def __init__(self, reason, *, model):
        super().__init__(reason)
        self.reason = reason
        self.model = model


def _strict_vision_json(content):
    if not isinstance(content, str):
        raise RuntimeError("vision_response_invalid")
    candidate = content.strip()
    if candidate.startswith("```") and candidate.endswith("```"):
        candidate = candidate[3:-3].strip()
        if candidate.startswith("json"):
            candidate = candidate[4:].lstrip()
    try:
        result = json.loads(candidate)
    except (ValueError, TypeError) as error:
        raise RuntimeError("vision_response_invalid") from error
    if (not isinstance(result, dict) or result.get("verdict") not in {"clean", "text", "unavailable"}
            or not isinstance(result.get("reason"), str) or not result["reason"].strip()):
        raise RuntimeError("vision_response_invalid")
    return {"verdict": result["verdict"], "reason": result["reason"]}


_TEXT_POLICY = (
    'Inspect every supplied frame before our caption stage. Return text only for '
    'writing added on top of the picture: captions, subtitles, titles, watermarks, '
    'app or platform logos, user-interface chrome, stickers, overlaid timestamps, '
    'numbers or progress bars. Tiny or brief overlays still count. '
    'Return clean when the only writing physically belongs to the depicted scene: '
    'road signs and their numbers, licence plates, hub logos and vehicle badges, '
    'clothing marks, storefronts, packaging, printed paper, graffiti or instrument '
    'dials. Scene text must not be reported as text regardless of size or legibility. '
    'Return unavailable if any frame is unreadable or you cannot distinguish an '
    'overlay from scene text. Describe the scene, observed writing and its origin. '
)


def _vision_request(samples, deadline, *, url, model, provider, key=""):
    content = [{"type": "text", "text": _TEXT_POLICY +
                'Return ONLY JSON {"verdict":"clean"|"text"|"unavailable",'
                '"reason":"describe the visible evidence"}.'}]
    for sample in samples:
        content.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + sample}})
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    with httpx.Client(timeout=min(60, max(.1, deadline-time.monotonic())), follow_redirects=False) as client:
        with client.stream("POST", url, headers=headers, json={
            "model": model, "messages": [{"role": "user", "content": content}],
            "temperature": 0, "max_tokens": 512}) as response:
            response.raise_for_status()
            body = bytearray()
            for chunk in response.iter_bytes(chunk_size=4096):
                if time.monotonic() > deadline:
                    raise RuntimeError("vision_timeout")
                if len(body) + len(chunk) > 65536:
                    raise RuntimeError("vision_response_oversized")
                body.extend(chunk)
            try:
                payload = json.loads(body)
                if isinstance(payload, dict) and str(payload.get("code")) == "1305":
                    raise RuntimeError("vision_provider_1305")
                result = _strict_vision_json(payload["choices"][0]["message"]["content"])
            except (ValueError, KeyError, IndexError, TypeError) as error:
                raise RuntimeError("vision_response_invalid") from error
    result["model"] = {"name": model, "provider": provider, "urlHost": urlparse(url).hostname, "fallback": False, "fallbackReason": None}
    return result


def _bounded_response_json(response, deadline):
    body = bytearray()
    for chunk in response.iter_bytes(chunk_size=4096):
        if time.monotonic() > deadline:
            raise RuntimeError("vision_timeout")
        if len(body) + len(chunk) > 65536:
            raise RuntimeError("vision_response_oversized")
        body.extend(chunk)
    try:
        return json.loads(body)
    except (ValueError, TypeError) as error:
        raise RuntimeError("vision_response_invalid") from error


def _replicate_vision_request(samples, deadline, *, token):
    if not token:
        raise RuntimeError("vision_credentials_unavailable")
    results = []
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Prefer": "wait=60",
    }
    prompt = _TEXT_POLICY + (
        'Return exactly one JSON '
        'object and nothing else. It must contain exactly two string fields named '
        'verdict and reason. verdict must be exactly clean, text, or unavailable. '
        'Keep reason under 200 characters.'
    )
    with httpx.Client(timeout=min(60, max(.1, deadline-time.monotonic())), follow_redirects=False) as client:
        for start in range(0, len(samples), REPLICATE_VISION_BATCH):
            batch = samples[start:start + REPLICATE_VISION_BATCH]
            with client.stream("POST", REPLICATE_VISION_URL, headers=headers, json={
                "input": {
                    "prompt": prompt,
                    "images": ["data:image/jpeg;base64," + sample for sample in batch],
                    "temperature": 0,
                    "thinking_budget": 0,
                    "max_output_tokens": 1024,
                },
            }) as response:
                response.raise_for_status()
                payload = _bounded_response_json(response, deadline)
            while payload.get("status") in {"starting", "processing"}:
                poll_url = payload.get("urls", {}).get("get")
                parsed = urlparse(poll_url) if isinstance(poll_url, str) else None
                if (parsed is None or parsed.scheme != "https"
                        or parsed.hostname != "api.replicate.com"
                        or not parsed.path.startswith("/v1/predictions/")):
                    raise RuntimeError("vision_response_invalid")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise RuntimeError("vision_timeout")
                time.sleep(min(1, remaining))
                with client.stream("GET", poll_url, headers={
                    "Authorization": f"Bearer {token}",
                }) as response:
                    response.raise_for_status()
                    payload = _bounded_response_json(response, deadline)
            if payload.get("status") != "succeeded" or not isinstance(payload.get("output"), list):
                raise RuntimeError("vision_service_unavailable")
            if not all(isinstance(part, str) for part in payload["output"]):
                raise RuntimeError("vision_response_invalid")
            results.append(_strict_vision_json("".join(payload["output"])))
    if any(result["verdict"] == "text" for result in results):
        verdict = "text"
    elif any(result["verdict"] == "unavailable" for result in results):
        verdict = "unavailable"
    else:
        verdict = "clean"
    reason = "; ".join(result["reason"] for result in results)
    return {
        "verdict": verdict,
        "reason": reason,
        "model": {
            "name": REPLICATE_VISION_MODEL,
            "provider": "replicate",
            "urlHost": "api.replicate.com",
            "fallback": False,
            "fallbackReason": None,
        },
    }


def _vision(samples, deadline):
    key = os.environ.get("CONTENT_LAB_VISION_API_KEY", "").strip()
    primary_error = "vision_credentials_unavailable" if not key else None
    if primary_error is None:
        try:
            return _vision_request(samples, deadline, url=VISION_URL, model=MODEL, provider=VISION_PROVIDER, key=key)
        except httpx.TransportError as error:
            primary_error = "vision_timeout" if isinstance(error, httpx.TimeoutException) else "vision_transport_unavailable"
        except httpx.HTTPStatusError as error:
            primary_error = "vision_rate_limited" if error.response.status_code == 429 else "vision_service_unavailable"
        except RuntimeError as error:
            primary_error = str(error)
            if primary_error not in {"vision_timeout", "vision_rate_limited", "vision_service_unavailable", "vision_provider_1305", "vision_response_invalid", "vision_response_oversized"}:
                raise
    studio, hint = _studio_vision(samples, deadline)
    if studio is not None:
        # Only a config whose recorded agreement run passed may decide.
        studio["model"].update(fallback=True, fallbackReason=primary_error, studioHint=hint)
        return studio
    try:
        result = _hosted_vision_fallback(samples, deadline, primary_error)
    except VisionUnavailable as error:
        if hint:
            error.model["studioHint"] = hint
        raise
    if hint:
        result["model"]["studioHint"] = hint
    return result


def _studio_resident(url, model, deadline):
    """Is ``model`` already loaded on the Studio's Ollama? Never loads one."""
    parsed = urlparse(url)
    try:
        with httpx.Client(timeout=min(5, max(.1, deadline-time.monotonic())), follow_redirects=False) as client:
            response = client.get(f"{parsed.scheme}://{parsed.netloc}/api/ps")
            response.raise_for_status()
            return model in {m.get("name") for m in response.json().get("models") or [] if isinstance(m, dict)}
    except (httpx.HTTPError, ValueError, AttributeError):
        return False


def _studio_vision(samples, deadline):
    """Ask the Studio's local vision models (providers/backend_order.json, vision.studio).

    Returns ``(decisive_result_or_None, hint_or_None)``. The fast model answers
    first; the hard model is asked only when the fast one could not decide and,
    by default, only when it is already loaded. Local output is a hint recorded
    beside the hosted verdict unless the config carries a passing agreement run.
    """
    from providers import backend_order

    cfg = backend_order.studio_vision()
    if cfg is None:
        return None, None
    url = cfg["url"]
    limit = min(deadline, time.monotonic() + cfg["timeout_s"])
    hint = {"provider": "studio", "urlHost": urlparse(url).hostname, "authority": cfg["authority"]}
    decided, decided_model = None, None
    for tier in ("fast", "hard"):
        if decided is not None:
            break
        model = cfg[f"{tier}_model"]
        if cfg[f"{tier}_requires_resident"] and not _studio_resident(url, model, limit):
            hint[tier] = {"model": model, "skipped": "not_loaded"}
            continue
        try:
            result = _vision_request(samples, limit, url=url, model=model, provider="studio")
        except httpx.TransportError as error:
            hint[tier] = {"model": model, "error": "vision_timeout" if isinstance(error, httpx.TimeoutException) else "vision_transport_unavailable"}
            continue
        except httpx.HTTPStatusError:
            hint[tier] = {"model": model, "error": "vision_service_unavailable"}
            continue
        except RuntimeError as error:
            hint[tier] = {"model": model, "error": str(error)[:80]}
            continue
        hint[tier] = {"model": model, "verdict": result["verdict"], "reason": result["reason"][:200]}
        if result["verdict"] in ("clean", "text"):
            decided, decided_model = result, model
    # Only the model the agreement run measured may decide; any other tier's
    # answer stays a hint beside the hosted verdict.
    if (decided is not None and cfg["authority"] == "verdict"
            and decided_model == cfg.get("verdict_model")):
        return decided, hint
    return None, hint


def _hosted_vision_fallback(samples, deadline, primary_error):
    fallback_provider = "openai" if VISION_FALLBACK_MODEL == "gpt-4o-mini" else "ollama"
    if VISION_FALLBACK_MODEL not in ALLOWED_VISION_MODELS:
        raise VisionUnavailable("vision_model_not_allowed", model={"name": VISION_FALLBACK_MODEL, "provider": fallback_provider, "urlHost": urlparse(VISION_FALLBACK_URL).hostname, "fallback": True, "fallbackReason": primary_error})
    try:
        fallback_key = os.environ.get("CONTENT_LAB_VISION_FALLBACK_API_KEY", "").strip()
        result = _vision_request(samples, deadline, url=VISION_FALLBACK_URL, model=VISION_FALLBACK_MODEL, provider=fallback_provider, key=fallback_key)
        result["model"].update(fallback=True, fallbackReason=primary_error)
        return result
    except httpx.TransportError as error:
        fallback_error = "vision_timeout" if isinstance(error, httpx.TimeoutException) else "vision_transport_unavailable"
    except httpx.HTTPStatusError:
        fallback_error = "vision_service_unavailable"
    except RuntimeError as error:
        fallback_error = str(error)
    replicate_key = os.environ.get("REPLICATE_API_TOKEN", "").strip()
    if not replicate_key:
        raise VisionUnavailable("vision_unavailable_all_providers", model={
            "name": VISION_FALLBACK_MODEL, "provider": fallback_provider,
            "urlHost": urlparse(VISION_FALLBACK_URL).hostname, "fallback": True,
            "fallbackReason": primary_error, "fallbackError": fallback_error})
    try:
        result = _replicate_vision_request(samples, deadline, token=replicate_key)
        result["model"].update(
            fallback=True,
            fallbackReason=primary_error,
            priorFallbackError=fallback_error,
        )
        return result
    except httpx.TransportError as error:
        replicate_error = "vision_timeout" if isinstance(error, httpx.TimeoutException) else "vision_transport_unavailable"
    except httpx.HTTPStatusError as error:
        replicate_error = "vision_rate_limited" if error.response.status_code == 429 else "vision_service_unavailable"
    except RuntimeError as error:
        replicate_error = str(error)
    raise VisionUnavailable("vision_unavailable_all_providers", model={
        "name": REPLICATE_VISION_MODEL, "provider": "replicate", "urlHost": "api.replicate.com", "fallback": True,
        "fallbackReason": primary_error, "priorFallbackError": fallback_error,
        "fallbackError": replicate_error})


# v6: all providers share the scene-text/added-overlay policy. Earlier tokens
# must rescan the same exact bytes rather than reuse the old text policy. The
# algorithm token is engine-specific so a decision stored under one OCR engine
# can never be served as if the other produced it.
ALGORITHM = ("pp-ocrv6-small-vision-corroborated-v1" if ocr_engine.ENGINE == "ppocr"
             else "tesseract-psm12-words-vision-corroborated-v6")
VISION_JPEG_QUALITY = 95

# These failures describe a service/runtime that can be retried next cycle.
# Identity mismatches and positive text detections deliberately remain terminal.
_TRANSIENT_REASONS = frozenset({
    "scanner_busy_retry", "scan_timeout", "ocr_or_decoder_unavailable",
    "vision_rate_limited", "vision_auth_unavailable",
    "vision_credentials_unavailable", "vision_service_unavailable",
    "vision_transport_unavailable", "vision_timeout", "vision_response_invalid",
    "vision_response_oversized", "vision_provider_1305",
    "vision_unavailable_all_providers", "visual_evidence_unavailable",
})


def _defer_transient(decision, reason):
    if reason not in _TRANSIENT_REASONS:
        return
    decision["verdict"] = "unavailable"
    decision["reason"] = "scan_pending"
    decision["model"]["status"] = "unavailable"
    decision["model"]["reason"] = reason


def is_final_decision(decision) -> bool:
    """A stored decision that rescanning the same bytes cannot change.

    Clean and text are final, and so is every unavailable reason that
    `_defer_transient` did not turn into `scan_pending` (budget, identity and
    decode refusals). Serving these instead of a fresh `scan_pending` stops a
    clip that can never pass from being rescanned every poll, where it holds
    the single scanner ahead of every other job.
    """
    if not isinstance(decision, dict):
        return False
    verdict = decision.get("verdict")
    if verdict in {"clean", "text"}:
        return True
    return verdict == "unavailable" and decision.get("reason") not in {None, "scan_pending"}


def pending_decision(*, page_id, job_id, index, sha256, byte_count):
    if ocr_engine.ENGINE == "ppocr":
        ocr = {"engine": "pp-ocrv6-small", "status": "unavailable",
               "workingLongEdge": OCR_LONG_EDGE or "native",
               "minimumConfidence": ocr_engine.OCR_WORD_CONFIDENCE / 100,
               "minimumAlphanumericCharacters": ocr_engine.OCR_MIN_ALNUM,
               "orientations": [0], "candidateFrames": []}
    else:
        ocr = {"engine": "tesseract", "status": "unavailable", "psm": 12,
               "languages": ["eng", "osd"], "workingLongEdge": OCR_LONG_EDGE or "native",
               "minimumWordConfidence": OCR_WORD_CONFIDENCE,
               "minimumAlphanumericCharacters": 2, "orientations": [0, 180],
               "candidateFrames": []}
    return {"schema": SCHEMA, "verdict": "unavailable", "jobId": job_id, "outputIndex": index,
        "pageId": page_id, "sha256": sha256, "bytes": byte_count,
        "scannedAt": datetime.now(timezone.utc).isoformat(), "reason": "scan_pending",
        "sampling": {"mode": "all_frames", "algorithm": ALGORITHM, "frameCount": 0, "expectedFrameCount": 0},
        "model": {"name": MODEL, "provider": VISION_PROVIDER, "urlHost": urlparse(VISION_URL).hostname, "status": "unavailable", "fallback": False, "fallbackReason": None, "sampledFrames": []},
        "ocr": ocr}


def scan_artifact(path: Path, *, page_id: str, job_id: str, index: int, sha256: str, byte_count: int):
    decision = pending_decision(page_id=page_id, job_id=job_id, index=index, sha256=sha256, byte_count=byte_count)
    decision["reason"] = "scan_unavailable"
    if not _GATE.acquire(blocking=False):
        decision["reason"] = "scanner_busy_retry"
        _defer_transient(decision, decision["reason"])
        return decision
    deadline = time.monotonic() + TIMEOUT
    lock_file = None
    try:
        lock_fd = os.open(_lock_path(), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        lock_file = os.fdopen(lock_fd, "a+b")
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            decision["reason"] = "scanner_busy_retry"
            return decision
        if byte_count < 1 or byte_count > MAX_BYTES or path.stat().st_size != byte_count or _hash(path) != sha256:
            raise RuntimeError("artifact_identity_mismatch")
        if not all(shutil.which(tool) for tool in ("ffmpeg", "ffprobe")):
            raise RuntimeError("ocr_or_decoder_unavailable")
        if ocr_engine.ENGINE == "ppocr":
            if not ocr_engine.models_available():
                raise RuntimeError("ocr_or_decoder_unavailable")
        elif not shutil.which("tesseract"):
            raise RuntimeError("ocr_or_decoder_unavailable")
        width, height, expected, duration = _probe(path, deadline)
        decision["sampling"].update(expectedFrameCount=expected, width=width, height=height,
                                     durationSeconds=duration, durationMs=round(duration*1000))
        selected = {round(i*(expected-1)/min(15, expected-1)) for i in range(min(16, expected))} if expected > 1 else {0}
        samples, sample_numbers = [], []
        vision_bytes = 0
        decision["model"]["batches"] = []

        def verify_samples(images, numbers):
            # OCR locates candidates; the actual frame must corroborate them.
            # Every candidate is included, including transient frames outside
            # the uniform sample. Batches keep model inputs and memory bounded.
            decision["model"]["sampledFrames"].extend(numbers)
            model = _vision(images, deadline)
            decision["model"].update(model.get("model", {}), status=model["verdict"], reason=model["reason"][:500])
            decision["model"]["batches"].append({
                **model.get("model", {}), "status": model["verdict"],
                "sampledFrames": list(numbers), "reason": model["reason"][:500],
            })
            if model["verdict"] != "clean":
                decision.update(verdict=model["verdict"], reason="pre_existing_text_vision" if model["verdict"] == "text" else "vision_uncertain")
                return False
            return True

        for number, frame, text in _scanned_frames(path, width, height, deadline, expected):
            if number >= expected or number >= MAX_FRAMES:
                raise RuntimeError("frame_count_mismatch")
            decision["sampling"]["frameCount"] = number + 1
            if text:
                decision["ocr"]["candidateFrames"].append(number)
            if number in selected or text:
                image = Image.frombytes("RGB", (width, height), frame)
                encoded = io.BytesIO()
                image.save(encoded, format="JPEG", quality=VISION_JPEG_QUALITY)
                sample = base64.b64encode(encoded.getvalue()).decode()
                vision_bytes += len(sample)
                if vision_bytes > MAX_VISION_BYTES:
                    raise RuntimeError("vision_input_budget_exceeded")
                if text:
                    # A brief caption was missed when hidden among 15 scenery
                    # frames. Present each OCR candidate on its own.
                    if not verify_samples([sample], [number]):
                        return decision
                else:
                    samples.append(sample)
                    sample_numbers.append(number)
                    if len(samples) == 16:
                        if not verify_samples(samples, sample_numbers):
                            return decision
                        samples.clear()
                        sample_numbers.clear()
        if decision["sampling"]["frameCount"] != expected or _hash(path) != sha256:
            raise RuntimeError("incomplete_or_changed_artifact")
        if samples and not verify_samples(samples, sample_numbers):
            return decision
        if _hash(path) != sha256:
            raise RuntimeError("incomplete_or_changed_artifact")
        decision["ocr"]["status"] = "clean"
        decision.update(verdict="clean", reason="full_frame_ocr_and_vision_clean")
    except subprocess.TimeoutExpired:
        decision["reason"] = "scan_timeout"
    except VisionUnavailable as exc:
        decision["reason"] = exc.reason
        decision["model"].update(exc.model)
    except httpx.TimeoutException:
        decision["reason"] = "vision_timeout"
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        decision["reason"] = "vision_rate_limited" if code == 429 else "vision_auth_unavailable" if code in {401, 403} else "vision_service_unavailable"
        decision["model"]["reason"] = decision["reason"]
    except Exception as exc:
        # No remote body, credentials, or local filenames enter operator evidence.
        allowed = {"artifact_identity_mismatch", "ocr_or_decoder_unavailable", "frame_budget_exceeded",
            "scan_timeout", "incomplete_decode", "frame_count_mismatch", "incomplete_or_changed_artifact",
            "vision_input_budget_exceeded", "vision_credentials_unavailable", "vision_response_invalid", "vision_response_oversized", "vision_model_not_allowed", "vision_unavailable_all_providers", "detector_process_failed"}
        decision["reason"] = str(exc) if str(exc) in allowed else "visual_evidence_unavailable"
    finally:
        _defer_transient(decision, decision["reason"])

        decision["scannedAt"] = datetime.now(timezone.utc).isoformat()
        if lock_file is not None:
            lock_file.close()
        _GATE.release()
    return decision
