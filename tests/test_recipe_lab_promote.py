"""Promoting a finished sweep zeros the seed for each sampler layout.

H3, LTX and Hunyuan keep the seed on a RandomNoise node. Wan keeps it on the
high-noise sampler, and Kandinsky keeps it on KSampler. Looking only for a
noise node raised KeyError before either workflow file was saved.

A sweep also writes that graph before the vision judge runs. A judge timeout
used to skip the write, and rescore could clear the error without ever
recreating the file promote opens.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SEED = 424242


def _load():
    spec = importlib.util.spec_from_file_location(
        "recipe_lab_promote_under_test", ROOT / "tools" / "recipe_lab.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _promote(mod, tmp_path, variant, graph):
    run = tmp_path / variant
    run.mkdir()
    (run / "spec.json").write_text(json.dumps({
        "name": variant, "format": "truck-scenic", "family": "truck",
        "variants": [{"name": variant}],
    }))
    row = {
        "variant": variant, "file": f"{variant}__r00.mp4", "knobs": {"steps": 8},
        "prompt_edits": [], "seconds": 11, "facts": {}, "checks": {"brightness": True},
    }
    (run / "results.jsonl").write_text(json.dumps(row) + "\n")
    (run / f"{variant}__r00.graph.json").write_text(json.dumps(graph))
    repo_dir = tmp_path / variant / "repo-workflows"
    comfy_dir = tmp_path / variant / "comfy-parent" / "content-lab"
    comfy_dir.parent.mkdir(parents=True)
    mod.WORKFLOW_DIR = repo_dir
    mod.COMFY_USER_WORKFLOWS = comfy_dir
    written = mod.promote(run, variant)
    assert [path.name for path in written] == [f"truck.{variant}.json", f"truck.{variant}.json"]
    record = json.loads(written[0].read_text())
    saved = json.loads(written[1].read_text())
    assert record["workflow"] == saved
    assert record["prompt_placeholder"] == mod.PROMPT_PLACEHOLDER
    return saved


def test_wan_hunyuan_and_kandinsky_sweeps_promote_with_a_zero_seed(tmp_path):
    mod = _load()
    wan = mod.build_graph("a red pickup on a road", {
        "model_id": "comfyui/wan-2.2-t2v-14b", "resolution": "720p",
        "aspect_ratio": "16:9", "duration": 3, "go_fast": True,
    }, {}, SEED)
    assert "noise" not in wan
    assert wan["sample_high"]["inputs"]["noise_seed"] == SEED
    saved = _promote(mod, tmp_path, "wan-fast", wan)
    assert saved["positive"]["inputs"]["text"] == mod.PROMPT_PLACEHOLDER
    assert saved["sample_high"]["inputs"]["noise_seed"] == 0
    assert saved["sample_low"]["inputs"]["noise_seed"] == 0
    assert saved["sample_low"]["inputs"]["add_noise"] == "disable"

    hunyuan = mod.build_hunyuan_graph(
        "a red pickup on a road", {"width": 1344, "height": 768, "duration": 3}, {}, SEED)
    assert hunyuan["noise"]["inputs"]["noise_seed"] == SEED
    assert "seed" not in hunyuan["sample"]["inputs"]
    saved = _promote(mod, tmp_path, "hy-catalog", hunyuan)
    assert saved["positive"]["inputs"]["text"] == mod.PROMPT_PLACEHOLDER
    assert saved["noise"]["inputs"]["noise_seed"] == 0

    kandinsky = mod.build_kandinsky_graph(
        "a red pickup on a road", {"width": 1280, "height": 720, "duration": 3}, {}, SEED)
    assert "noise" not in kandinsky
    assert kandinsky["sample"]["inputs"]["seed"] == SEED
    saved = _promote(mod, tmp_path, "k5-catalog", kandinsky)
    assert saved["positive"]["inputs"]["text"] == mod.PROMPT_PLACEHOLDER
    assert saved["sample"]["inputs"]["seed"] == 0
    assert saved["sample"]["inputs"]["steps"] == 50


def test_wan_sweep_duration_becomes_a_supported_frame_count():
    """Wan renders num_frames at 16 fps. A duration of 3, 2 or 6 seconds has to change that count."""
    mod = _load()
    spec = json.loads((ROOT / "tools" / "recipe_lab_specs" / "truck_wan22.json").read_text())
    three = mod.build_graph("a red pickup on a road", spec["base"], {}, SEED)
    two = mod.build_graph("a red pickup on a road", spec["base"], {"duration": 2}, SEED)
    six = mod.build_graph("a red pickup on a road", spec["base"], {"duration": 6}, SEED)
    assert three["latent"]["inputs"]["length"] == 49          # 3s * 16 fps, snapped to 4n+1
    assert two["latent"]["inputs"]["length"] == 33
    assert six["latent"]["inputs"]["length"] == 97
    assert three["video"]["inputs"]["fps"] == 16
    assert three["latent"]["inputs"]["length"] != 81          # the old ignored default

    both = dict(spec["base"])
    both["num_frames"] = 81
    overridden = mod.build_graph("a red pickup on a road", both, {"duration": 6}, SEED)
    assert overridden["latent"]["inputs"]["length"] == 97

    rated = dict(spec["base"])
    rated["frames_per_second"] = 24
    faster = mod.build_graph("a red pickup on a road", rated, {}, SEED)
    assert faster["latent"]["inputs"]["length"] == 73         # 3s * 24 fps, snapped to 4n+1
    assert faster["video"]["inputs"]["fps"] == 24

    long = mod.build_graph("a red pickup on a road", spec["base"], {"duration": 30}, SEED)
    assert long["latent"]["inputs"]["length"] == 161          # Wan's upper bound

    h3 = mod.build_graph("a red pickup on a road", {
        "model_id": "comfyui/minimax-h3-fl2va", "variant": "landscape",
        "duration": 3, "go_fast": True,
    }, {}, SEED)
    assert h3["h3"]["inputs"]["length"] == 73                 # H3 still reads duration itself


def test_h3_and_ltx_keep_their_noise_node_and_the_fixed_second_pass(tmp_path):
    mod = _load()
    h3 = mod.build_graph("a red pickup on a road", {
        "model_id": "comfyui/minimax-h3-fl2va", "variant": "landscape",
        "duration": 3, "go_fast": True,
    }, {}, SEED)
    assert h3["noise"]["inputs"]["noise_seed"] == SEED
    saved = _promote(mod, tmp_path, "h3-fast", h3)
    assert saved["h3"]["inputs"]["prompt"] == mod.PROMPT_PLACEHOLDER
    assert saved["noise"]["inputs"]["noise_seed"] == 0

    ltx = mod.build_ltx23_graph(
        "a red pickup on a road", {"width": 1344, "height": 768, "duration": 3}, {}, SEED)
    assert ltx["noise"]["inputs"]["noise_seed"] == SEED
    assert ltx["noise2"]["inputs"]["noise_seed"] == 42
    saved = _promote(mod, tmp_path, "ltx-catalog", ltx)
    assert saved["positive"]["inputs"]["text"] == mod.PROMPT_PLACEHOLDER
    assert saved["noise"]["inputs"]["noise_seed"] == 0
    assert saved["noise2"]["inputs"]["noise_seed"] == 42


def test_a_judge_failure_still_leaves_the_rendered_graph_for_promote(tmp_path, monkeypatch):
    mod = _load()
    lab = tmp_path / "lab"
    lab.mkdir()
    run = tmp_path / "run"
    monkeypatch.setattr(mod, "LAB_DIR", lab)
    graph = {
        "noise": {"class_type": "RandomNoise", "inputs": {"noise_seed": SEED}},
        "positive": {"class_type": "CLIPTextEncode", "inputs": {"text": "a red pickup"}},
    }
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(json.dumps({
        "name": "tiny",
        "format": "truck-scenic",
        "family": "truck",
        "base": {},
        "combinations": [0],
        "seed": 1,
        "variants": [{"name": "plain"}],
    }))

    async def render(client, built, dest):
        assert built == graph
        dest.write_bytes(b"mp4")
        return 1.25

    def score_down(video, spec):
        assert (run / "plain__r00.graph.json").is_file()
        raise RuntimeError("vision judge unavailable (Ollama not answering); clip left unjudged")

    def contact_strip(*args, **kwargs):
        raise AssertionError("contact strip ran after the judge failed")

    monkeypatch.setattr(mod, "catalog_prompt", lambda *args, **kwargs: ("a red pickup", {}))
    monkeypatch.setattr(mod, "build_graph", lambda *args, **kwargs: graph)
    monkeypatch.setattr(mod, "render", render)
    monkeypatch.setattr(mod, "score", score_down)
    monkeypatch.setattr(mod, "contact_strip", contact_strip)

    asyncio.run(mod.sweep(spec_path, 1, run))

    saved_graph = json.loads((run / "plain__r00.graph.json").read_text())
    assert saved_graph == graph
    row = mod.load_results(run)[0]
    assert row["file"] == "plain__r00.mp4"
    assert "vision judge unavailable" in row["error"]
    assert (run / "plain__r00.mp4").read_bytes() == b"mp4"

    def score_ok(video, spec):
        return {
            "frames": 4, "brightness": 40, "opening_ratio": 1, "red_fraction": 0, "motion": 1,
        }, {"brightness": True}

    monkeypatch.setattr(mod, "score", score_ok)
    mod.rescore(run)
    recovered = mod.load_results(run)[0]
    assert "error" not in recovered
    assert recovered["checks"] == {"brightness": True}
    assert json.loads((run / "plain__r00.graph.json").read_text()) == graph

    mod.WORKFLOW_DIR = tmp_path / "workflows"
    mod.COMFY_USER_WORKFLOWS = tmp_path / "no-comfy" / "content-lab"
    written = mod.promote(run, "plain")
    record = json.loads(written[0].read_text())
    assert record["workflow"]["positive"]["inputs"]["text"] == mod.PROMPT_PLACEHOLDER
    assert record["workflow"]["noise"]["inputs"]["noise_seed"] == 0
