"""Local (no-GPU) tests for the Kaggle LTX benchmark script.

These cover everything that can be verified without a Kaggle account:
case validation, reference lookup, the CogVideoX-on-T4 routing block as
reported by the benchmark, and the episode extrapolation math. The actual
GPU timing run happens on Kaggle; see docs/KAGGLE_LTX_BENCHMARK_HE.md.
"""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "kaggle" / "benchmark_ltx_i2v.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("benchmark_ltx_i2v", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses resolves the module by name
    spec.loader.exec_module(module)
    return module


bench = _load_module()


def test_production_case_mirrors_animate_episode_defaults():
    production = bench.CASES["production"]
    assert (production.width, production.height) == (768, 448)
    assert production.num_frames == 121
    assert production.num_inference_steps == 32
    assert production.guidance_scale == 3.5
    assert production.output_seconds == pytest.approx(121 / 24)


def test_case_validation_rejects_bad_frames_and_dims():
    with pytest.raises(ValueError, match="8k\\+1"):
        bench.BenchmarkCase("bad", 768, 448, 120, 32, 3.5).validate()
    with pytest.raises(ValueError, match="multiples of 32"):
        bench.BenchmarkCase("bad", 770, 448, 121, 32, 3.5).validate()


def test_select_cases_rejects_unknown_and_empty():
    assert [c.name for c in bench.select_cases("smoke, production")] == ["smoke", "production"]
    with pytest.raises(ValueError, match="Unknown benchmark"):
        bench.select_cases("cogvideox")
    with pytest.raises(ValueError, match="empty"):
        bench.select_cases(" , ")


def test_missing_reference_fails_loudly(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("BENCH_REFERENCE_IMAGE", raising=False)
    with pytest.raises(FileNotFoundError, match="Reference image not found"):
        bench.find_reference_image(str(tmp_path / "nope.jpg"))


def test_routing_check_blocks_cogvideox_on_t4_and_allows_l4():
    t4 = bench.routing_check("Tesla T4", (7, 5), 15.0)
    assert t4["status"] == "checked"
    assert t4["supports_cogvideox"] is False
    assert t4["environment_broll_hybrid"] == "ltx-i2v-0.9.5"
    assert t4["environment_broll_requested_cogvideox"] == "ltx-i2v-0.9.5"
    assert t4["character_action_hybrid"] == "ltx-i2v-0.9.5"

    l4 = bench.routing_check("NVIDIA L4", (8, 9), 22.0)
    assert l4["supports_cogvideox"] is True
    assert l4["environment_broll_hybrid"] == "cogvideox-2b"
    assert l4["character_action_hybrid"] == "ltx-i2v-0.9.5"


def test_episode_extrapolation_math_and_guards():
    result = bench.episode_extrapolation(300.0, scenes=18)
    assert result["estimated_total_seconds"] == 5400.0
    assert result["estimated_total_hours"] == 1.5
    with pytest.raises(ValueError):
        bench.episode_extrapolation(0)
    with pytest.raises(ValueError):
        bench.episode_extrapolation(float("nan"))


def test_dry_run_cli_with_repo_reference_image():
    reference = REPO / "assets" / "world_kids_character_master.jpg"
    completed = subprocess.run(
        [sys.executable, str(SCRIPT), "--dry-run", "--reference", str(reference)],
        capture_output=True, text=True, timeout=60,
    )
    assert completed.returncode == 0, completed.stderr
    plan = json.loads(completed.stdout)
    assert plan["model_id"] == "Lightricks/LTX-Video-0.9.5"
    assert plan["cost_usd"] == 0.0
    assert [c["name"] for c in plan["cases"]] == ["smoke", "production"]
    assert plan["simulated_routing_t4"]["supports_cogvideox"] is False
    assert plan["simulated_routing_l4"]["supports_cogvideox"] is True
