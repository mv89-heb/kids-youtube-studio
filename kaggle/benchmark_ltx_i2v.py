"""LTX-Video 0.9.5 Image-to-Video benchmark for a Kaggle free GPU (T4).

Purpose: measure, on the owner's own Kaggle account, how long one LTX I2V
scene actually takes with the exact production settings used by
``kaggle/animate_episode.py`` (fp16 on Turing, sequential CPU offload, VAE
tiling/slicing), and record peak VRAM plus the CogVideoX routing decision for
the detected GPU. The output JSON replaces the planning estimates in
``docs/KAGGLE_LTX_BENCHMARK_HE.md`` with measured numbers.

Cost policy: $0 only. This script runs open-weight local inference on the
Kaggle GPU attached to the kernel. It never calls a paid API, and it refuses
to run on CPU (a silent CPU fallback would burn the session, not money, but
would produce meaningless timings).

Inputs (Kaggle): attach a private dataset containing
- the character reference image (default name:
  ``world_kids_character_master.jpg``), and
- ``video_routing.py`` copied next to this script (same convention as
  ``animate_episode.py``) so the CogVideoX hardware gate can be checked
  against the real detected GPU. If it is missing, the benchmark still runs
  but records ``routing_check.status = "skipped_missing_video_routing"``.

Outputs (default ``/kaggle/working/benchmark/``):
- ``benchmark_<case>.mp4`` per case
- ``benchmark_result.json`` with GPU, phases timing, peak VRAM, routing
  decision and an extrapolated per-episode estimate.

Local validation without a GPU or model download:

    python kaggle/benchmark_ltx_i2v.py --dry-run \
        --reference assets/world_kids_character_master.jpg

Environment overrides (all recorded in the result JSON):
    BENCH_MODEL_ID       default Lightricks/LTX-Video-0.9.5
    BENCH_REFERENCE_IMAGE  explicit reference image path
    BENCH_OUTPUT_DIR     default /kaggle/working/benchmark on Kaggle
    BENCH_CASES          comma list: smoke,production (default both)
    BENCH_PROMPT         English motion prompt
    BENCH_SEED           default 1001 (matches scene 1 in animate_episode)
"""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Optional

DEFAULT_MODEL_ID = "Lightricks/LTX-Video-0.9.5"
DEFAULT_REFERENCE_NAME = "world_kids_character_master.jpg"
DEFAULT_PROMPT = (
    "Original preschool story character in a moonlit meadow waves gently, "
    "blinks and looks around. Clean modern 2D cel-shaded children's "
    "television animation, crisp colored outlines, warm painterly "
    "background, soft natural light, no text."
)
NEGATIVE_PROMPT = (
    "static image, frozen background, still frame, slideshow, worst quality, "
    "blurry, jittery, distorted face, extra limbs, morphing, photorealistic, "
    "text, watermark, logo, scary, dark horror"
)
FPS = 24


@dataclass(frozen=True)
class BenchmarkCase:
    """One measured generation. Frames must be 8k+1 (LTX temporal VAE)."""

    name: str
    width: int
    height: int
    num_frames: int
    num_inference_steps: int
    guidance_scale: float

    def validate(self) -> None:
        if self.width % 32 or self.height % 32:
            raise ValueError(
                f"case {self.name}: width/height must be multiples of 32, "
                f"got {self.width}x{self.height}"
            )
        if self.num_frames < 9 or (self.num_frames - 1) % 8:
            raise ValueError(
                f"case {self.name}: num_frames must be 8k+1 (>=9), "
                f"got {self.num_frames}"
            )
        if self.num_inference_steps < 1:
            raise ValueError(f"case {self.name}: steps must be >= 1")

    @property
    def output_seconds(self) -> float:
        return self.num_frames / FPS


# "production" mirrors animate_episode.py defaults (768x448, 121 frames,
# 32 steps, guidance 3.5). "smoke" is the cheap first check: if smoke OOMs
# or takes far longer than the documented estimate, stop before production.
CASES: dict[str, BenchmarkCase] = {
    "smoke": BenchmarkCase("smoke", 768, 448, 49, 20, 3.5),
    "production": BenchmarkCase("production", 768, 448, 121, 32, 3.5),
}


def select_cases(spec: str) -> list[BenchmarkCase]:
    names = [part.strip().lower() for part in spec.split(",") if part.strip()]
    if not names:
        raise ValueError("BENCH_CASES is empty; expected e.g. 'smoke,production'")
    unknown = [name for name in names if name not in CASES]
    if unknown:
        raise ValueError(f"Unknown benchmark case(s): {unknown}; known: {sorted(CASES)}")
    cases = [CASES[name] for name in names]
    for case in cases:
        case.validate()
    return cases


def find_reference_image(explicit: Optional[str] = None) -> Path:
    """Locate the character reference; fail loudly instead of synthesizing one."""
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    env_path = os.getenv("BENCH_REFERENCE_IMAGE")
    if env_path:
        candidates.append(Path(env_path))
    kaggle_input = Path("/kaggle/input")
    if kaggle_input.is_dir():
        candidates.extend(sorted(kaggle_input.rglob(DEFAULT_REFERENCE_NAME)))
        candidates.extend(sorted(kaggle_input.rglob("reference.jpg")))
        candidates.extend(sorted(kaggle_input.rglob("reference.png")))
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(
        "Reference image not found. Attach a private Kaggle dataset containing "
        f"{DEFAULT_REFERENCE_NAME} (or set BENCH_REFERENCE_IMAGE / pass "
        "--reference). The benchmark intentionally does not invent a "
        "substitute image: identity preservation is part of what is measured."
    )


def routing_check(
    device_name: str,
    compute_capability: tuple[int, int],
    total_memory_gb: float,
) -> dict[str, Any]:
    """Ask the production router what it would do on this GPU.

    On Kaggle, video_routing.py is copied beside this script. Locally it is
    imported from the repo's app package. If neither is available the check
    is reported as skipped, never silently assumed to pass.
    """
    resolve = None
    try:
        from video_routing import resolve_video_provider, supports_cogvideox  # type: ignore

        resolve = (resolve_video_provider, supports_cogvideox)
    except ImportError:
        try:
            sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
            from app.video_routing import resolve_video_provider, supports_cogvideox

            resolve = (resolve_video_provider, supports_cogvideox)
        except ImportError:
            resolve = None
    if resolve is None:
        return {"status": "skipped_missing_video_routing"}
    resolve_video_provider, supports_cogvideox = resolve
    common = {
        "device_name": device_name,
        "compute_capability": compute_capability,
        "total_memory_gb": total_memory_gb,
    }
    return {
        "status": "checked",
        "supports_cogvideox": supports_cogvideox(**common),
        "environment_broll_hybrid": resolve_video_provider(
            {"visual_role": "environment_broll"}, "hybrid", **common
        ),
        "environment_broll_requested_cogvideox": resolve_video_provider(
            {"visual_role": "environment_broll"}, "cogvideox", **common
        ),
        "character_action_hybrid": resolve_video_provider(
            {"visual_role": "character_action"}, "hybrid", **common
        ),
    }


def episode_extrapolation(seconds_per_scene: float, scenes: int = 18) -> dict[str, Any]:
    """Linear extrapolation only; model load/download is paid once per session."""
    if not math.isfinite(seconds_per_scene) or seconds_per_scene <= 0:
        raise ValueError("seconds_per_scene must be a positive finite number")
    total = seconds_per_scene * scenes
    return {
        "scenes": scenes,
        "seconds_per_scene": round(seconds_per_scene, 2),
        "estimated_total_seconds": round(total, 2),
        "estimated_total_hours": round(total / 3600, 3),
        "note": "Linear extrapolation from one scene; excludes one-time model "
        "download/load and assumes identical settings per scene.",
    }


def build_plan(cases: list[BenchmarkCase], reference: Path, model_id: str) -> dict[str, Any]:
    return {
        "model_id": model_id,
        "reference_image": str(reference),
        "fps": FPS,
        "cases": [asdict(case) | {"output_seconds": round(case.output_seconds, 3)} for case in cases],
        "simulated_routing_t4": routing_check("Tesla T4", (7, 5), 15.0),
        "simulated_routing_l4": routing_check("NVIDIA L4", (8, 9), 22.0),
        "cost_usd": 0.0,
        "paid_api_calls": "none; open-weight local inference on Kaggle GPU only",
    }


def _install_deps() -> float:
    start = time.perf_counter()
    subprocess.check_call(
        [
            sys.executable, "-m", "pip", "install", "-q",
            "diffusers>=0.32.2,<1.0",
            "transformers>=4.44.0,<5.0",
            "accelerate>=0.33.0",
            "sentencepiece",
            "protobuf",
            "imageio",
            "imageio-ffmpeg",
            "Pillow",
        ]
    )
    return time.perf_counter() - start


def run_benchmark(cases: list[BenchmarkCase], reference: Path, model_id: str,
                  output_dir: Path, prompt: str, seed: int,
                  install_deps: bool) -> dict[str, Any]:
    phases: dict[str, float] = {}
    if install_deps:
        phases["pip_install_seconds"] = round(_install_deps(), 2)

    import torch
    from diffusers import LTXImageToVideoPipeline
    from diffusers.utils import export_to_video, load_image

    if not torch.cuda.is_available():
        raise RuntimeError(
            "No CUDA GPU detected. Enable the Kaggle GPU accelerator "
            "(GPU T4 x2) and internet, then rerun. Refusing a CPU run: "
            "timings would be meaningless."
        )

    device_name = torch.cuda.get_device_name(0)
    capability = torch.cuda.get_device_capability(0)
    total_memory_gb = torch.cuda.get_device_properties(0).total_memory / (1024 ** 3)
    # Same dtype policy as animate_episode.py: T4 (Turing, 7.5) has no bf16.
    dtype = torch.bfloat16 if capability[0] >= 8 else torch.float16

    output_dir.mkdir(parents=True, exist_ok=True)
    result: dict[str, Any] = {
        "model_id": model_id,
        "reference_image": str(reference),
        "prompt": prompt,
        "seed": seed,
        "gpu": {
            "name": device_name,
            "compute_capability": list(capability),
            "total_memory_gb": round(total_memory_gb, 2),
            "dtype": str(dtype),
            "torch_version": torch.__version__,
        },
        "routing_check_detected_gpu": routing_check(device_name, capability, total_memory_gb),
        "phases": phases,
        "cases": [],
        "cost_usd": 0.0,
    }
    print(f"[bench] GPU={device_name} cc={capability} VRAM={total_memory_gb:.1f}GB "
          f"dtype={dtype} model={model_id}", flush=True)
    print(f"[bench] routing={result['routing_check_detected_gpu']}", flush=True)

    load_start = time.perf_counter()
    pipe = LTXImageToVideoPipeline.from_pretrained(model_id, torch_dtype=dtype)
    pipe.enable_sequential_cpu_offload()
    if hasattr(pipe, "vae") and hasattr(pipe.vae, "enable_tiling"):
        pipe.vae.enable_tiling()
    if hasattr(pipe, "vae") and hasattr(pipe.vae, "enable_slicing"):
        pipe.vae.enable_slicing()
    phases["model_download_and_load_seconds"] = round(time.perf_counter() - load_start, 2)

    image = load_image(str(reference))
    for case in cases:
        torch.cuda.reset_peak_memory_stats(0)
        torch.cuda.synchronize(0)
        gen_start = time.perf_counter()
        generator = torch.Generator(device="cuda").manual_seed(seed)
        frames = pipe(
            image=image.resize((case.width, case.height)),
            prompt=prompt,
            negative_prompt=NEGATIVE_PROMPT,
            width=case.width,
            height=case.height,
            num_frames=case.num_frames,
            num_inference_steps=case.num_inference_steps,
            guidance_scale=case.guidance_scale,
            generator=generator,
        ).frames[0]
        torch.cuda.synchronize(0)
        generation_seconds = time.perf_counter() - gen_start

        output_path = output_dir / f"benchmark_{case.name}.mp4"
        export_start = time.perf_counter()
        export_to_video(frames, str(output_path), fps=FPS)
        export_seconds = time.perf_counter() - export_start

        case_result = asdict(case) | {
            "output_seconds": round(case.output_seconds, 3),
            "generation_seconds": round(generation_seconds, 2),
            "export_seconds": round(export_seconds, 2),
            "seconds_per_frame": round(generation_seconds / case.num_frames, 3),
            "seconds_per_output_second": round(generation_seconds / case.output_seconds, 2),
            "peak_vram_allocated_gb": round(torch.cuda.max_memory_allocated(0) / (1024 ** 3), 2),
            "peak_vram_reserved_gb": round(torch.cuda.max_memory_reserved(0) / (1024 ** 3), 2),
            "output_file": str(output_path),
            "output_bytes": output_path.stat().st_size,
        }
        result["cases"].append(case_result)
        print(f"[bench] {case.name}: {generation_seconds:.1f}s generation, "
              f"peak VRAM {case_result['peak_vram_allocated_gb']}GB, "
              f"{output_path} ({case_result['output_bytes']} bytes)", flush=True)

    production = next((c for c in result["cases"] if c["name"] == "production"), None)
    if production is not None:
        result["episode_extrapolation_from_production"] = episode_extrapolation(
            production["generation_seconds"] + production["export_seconds"]
        )

    result_path = output_dir / "benchmark_result.json"
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[bench] wrote {result_path}", flush=True)
    return result


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true",
                        help="Validate config/reference/routing only; no GPU, no download.")
    parser.add_argument("--reference", default=None, help="Reference image path.")
    parser.add_argument("--model-id", default=os.getenv("BENCH_MODEL_ID", DEFAULT_MODEL_ID))
    parser.add_argument("--cases", default=os.getenv("BENCH_CASES", "smoke,production"))
    parser.add_argument("--prompt", default=os.getenv("BENCH_PROMPT", DEFAULT_PROMPT))
    parser.add_argument("--seed", type=int, default=int(os.getenv("BENCH_SEED", "1001")))
    parser.add_argument(
        "--output-dir",
        default=os.getenv(
            "BENCH_OUTPUT_DIR",
            "/kaggle/working/benchmark" if Path("/kaggle/working").is_dir() else "benchmark_output",
        ),
    )
    parser.add_argument("--skip-install", action="store_true",
                        help="Skip pip install (deps already present).")
    args = parser.parse_args(argv)

    cases = select_cases(args.cases)
    reference = find_reference_image(args.reference)
    if args.dry_run:
        print(json.dumps(build_plan(cases, reference, args.model_id),
                         ensure_ascii=False, indent=2))
        return 0
    run_benchmark(cases, reference, args.model_id, Path(args.output_dir),
                  args.prompt, args.seed, install_deps=not args.skip_install)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
