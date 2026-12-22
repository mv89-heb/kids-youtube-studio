"""Hybrid Kaggle Free GPU animator for Kids YouTube Studio.

Character-action scenes use LTX-Video Image-to-Video so the original character
reference is preserved. Character-free environment cutaways can use CogVideoX-2B
Text-to-Video when the detected Kaggle GPU meets the conservative hardware gate.
Both are open-weight local inference paths; this script never calls paid video APIs.

Inputs under /kaggle/input/<dataset>/:
- kit_manifest.json
- scene_001.jpg, scene_002.jpg, ...
- video_routing.py (copied beside this script)

Outputs under /kaggle/working/animated/:
- scene_001.mp4, scene_002.mp4, ...
- video_manifest.json (actual model used per scene)
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from video_routing import (
    COGVIDEOX_PROVIDER,
    LTX_PROVIDER,
    resolve_video_provider,
)


def _install_deps() -> None:
    subprocess.check_call(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "-q",
            "diffusers>=0.32.2,<1.0",
            "transformers>=4.44.0,<5.0",
            "accelerate>=0.33.0",
            "optimum-quanto>=0.2.5",
            "sentencepiece",
            "protobuf",
            "imageio",
            "imageio-ffmpeg",
            "Pillow",
        ]
    )


def _find_manifest() -> Path:
    matches = list(Path("/kaggle/input").rglob("kit_manifest.json"))
    if not matches:
        raise FileNotFoundError(
            "Could not find kit_manifest.json under /kaggle/input. "
            "Attach the private episode dataset to this Kaggle kernel."
        )
    return matches[0]


def _load_ltx(torch: Any, model_id: str):
    from diffusers import LTXImageToVideoPipeline

    dtype = torch.bfloat16 if torch.cuda.get_device_capability(0)[0] >= 8 else torch.float16
    pipe = LTXImageToVideoPipeline.from_pretrained(model_id, torch_dtype=dtype)
    pipe.enable_sequential_cpu_offload()
    if hasattr(pipe, "vae") and hasattr(pipe.vae, "enable_tiling"):
        pipe.vae.enable_tiling()
    if hasattr(pipe, "vae") and hasattr(pipe.vae, "enable_slicing"):
        pipe.vae.enable_slicing()
    return pipe


def _load_cogvideox(torch: Any, model_id: str, quantization: str = "int8"):
    from diffusers import CogVideoXPipeline
    from optimum.quanto import freeze, qint8, quantize

    pipe = CogVideoXPipeline.from_pretrained(model_id, torch_dtype=torch.float16)
    if quantization.lower() in ("int8", "qint8"):
        # Quantize the three large modules before enabling sequential CPU offload.
        for module_name in ("text_encoder", "transformer", "vae"):
            module = getattr(pipe, module_name, None)
            if module is not None:
                quantize(module, weights=qint8)
                freeze(module)
    # Sequential offload keeps the quantized pipeline within free Kaggle GPU memory. 
    pipe.enable_sequential_cpu_offload()
    if hasattr(pipe, "vae") and hasattr(pipe.vae, "enable_slicing"):
        pipe.vae.enable_slicing()
    if hasattr(pipe, "vae") and hasattr(pipe.vae, "enable_tiling"):
        pipe.vae.enable_tiling()
    return pipe


def _ltx_scene(
    pipe: Any,
    torch: Any,
    load_image: Any,
    export_to_video: Any,
    entry: dict,
    dataset_dir: Path,
    out_dir: Path,
    style_suffix: str,
    negative_prompt: str,
    width: int,
    height: int,
    default_frames: int,
    num_steps: int,
    guidance_scale: float,
) -> Path:
    scene_num = int(entry["scene_number"])
    image_path = dataset_dir / entry["image_file"]
    if not image_path.is_file():
        image_path = dataset_dir / "images" / entry["image_file"]
    if not image_path.is_file():
        raise FileNotFoundError(f"Missing LTX keyframe for scene {scene_num}: {entry['image_file']}")

    audio_dur = float(entry.get("audio_duration") or 0.0)
    if audio_dur > 0:
        desired_frames = int(round((audio_dur + 0.45) * 24))
        k = max(10, min(18, int(round((desired_frames - 1) / 8.0))))
        num_frames = k * 8 + 1
    else:
        num_frames = default_frames

    scene_description = (entry.get("image_prompt_en") or "").strip()
    raw_motion = (entry.get("motion_prompt_en") or "").strip() or (
        "The original preschool story character moves gently, waves, blinks, and looks around."
    )
    prompt = f"{scene_description} {raw_motion} {style_suffix}".strip()
    image = load_image(str(image_path)).resize((width, height))
    generator = torch.Generator(device="cuda").manual_seed(1000 + scene_num)
    result = pipe(
        image=image,
        prompt=prompt,
        negative_prompt=negative_prompt,
        width=width,
        height=height,
        num_frames=num_frames,
        num_inference_steps=num_steps,
        guidance_scale=guidance_scale,
        generator=generator,
    )
    output = out_dir / f"scene_{scene_num:03d}.mp4"
    export_to_video(result.frames[0], str(output), fps=24)
    return output


def _cogvideox_scene(
    pipe: Any,
    torch: Any,
    export_to_video: Any,
    entry: dict,
    out_dir: Path,
    style_suffix: str,
    num_steps: int,
) -> Path:
    scene_num = int(entry["scene_number"])
    # CogVideoX-2B is text-to-video and accepts English prompts only.
    scene_description = (entry.get("image_prompt_en") or "").strip()
    motion = (entry.get("motion_prompt_en") or "").strip()
    prompt = (
        "Original gentle preschool animation cutaway. No people, no characters, no faces, "
        "no readable text, no logos. "
        f"{scene_description} {motion} {style_suffix}"
    ).strip()
    generator = torch.Generator(device="cuda").manual_seed(2000 + scene_num)
    result = pipe(
        prompt=prompt,
        num_videos_per_prompt=1,
        num_inference_steps=num_steps,
        num_frames=49,
        guidance_scale=6.0,
        generator=generator,
    )
    output = out_dir / f"scene_{scene_num:03d}.mp4"
    export_to_video(result.frames[0], str(output), fps=8)
    return output


def main() -> None:
    _install_deps()

    import torch
    from diffusers.utils import export_to_video, load_image

    if not torch.cuda.is_available():
        raise RuntimeError("Kaggle GPU is not enabled; refusing to run a slow CPU video generation job.")

    manifest_path = _find_manifest()
    dataset_dir = manifest_path.parent
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    scenes = manifest.get("scenes") or []
    if not scenes:
        raise RuntimeError("kit_manifest.json has no scenes.")

    out_dir = Path("/kaggle/working/animated")
    out_dir.mkdir(parents=True, exist_ok=True)

    device_name = torch.cuda.get_device_name(0)
    capability = torch.cuda.get_device_capability(0)
    total_memory_gb = torch.cuda.get_device_properties(0).total_memory / (1024 ** 3)
    engine = str(manifest.get("video_engine") or os.getenv("KAGGLE_VIDEO_ENGINE", "hybrid")).lower()
    ltx_model_id = os.getenv("KAGGLE_I2V_MODEL", "Lightricks/LTX-Video-0.9.5")
    cog_model_id = os.getenv("KAGGLE_COGVIDEOX_MODEL", "zai-org/CogVideoX-2b")
    cog_quantization = os.getenv("KAGGLE_COGVIDEOX_QUANTIZATION", "int8").lower()
    print(
        f"[Hybrid I2V] GPU={device_name}, capability={capability}, VRAM={total_memory_gb:.1f}GB, engine={engine}",
        flush=True,
    )

    width = int(os.getenv("KAGGLE_I2V_WIDTH", "768"))
    height = int(os.getenv("KAGGLE_I2V_HEIGHT", "448"))
    default_frames = int(os.getenv("KAGGLE_I2V_FRAMES", "121"))
    ltx_steps = int(os.getenv("KAGGLE_I2V_STEPS", "32"))
    cog_steps = int(os.getenv("KAGGLE_COGVIDEOX_STEPS", "30"))
    guidance_scale = float(os.getenv("KAGGLE_I2V_GUIDANCE", "3.5"))
    style = str(os.getenv("KAGGLE_I2V_STYLE", "2d_tv")).strip().lower()
    style_suffix = (
        "Clean modern 2D cel-shaded children's television animation, crisp colored outlines, "
        "warm painterly backgrounds, gentle expressive movement, soft natural light, no text."
        if style == "2d_tv"
        else "Original high-quality children's 3D animated film look, warm light, smooth gentle motion, no text."
    )
    negative_prompt = (
        "static image, frozen background, still frame, slideshow, worst quality, blurry, jittery, "
        "distorted face, extra limbs, morphing, photorealistic, text, watermark, logo, scary, dark horror"
    )

    work_items = []
    for entry in scenes:
        actual_provider = resolve_video_provider(
            scene={"visual_role": entry.get("visual_role", "character_action")},
            engine=engine,
            device_name=device_name,
            compute_capability=capability,
            total_memory_gb=total_memory_gb,
            quantization=cog_quantization,
        )
        work_items.append((entry, actual_provider))

    actual_providers: dict[str, str] = {}
    cog_items = [(entry, provider) for entry, provider in work_items if provider == COGVIDEOX_PROVIDER]
    ltx_items = [(entry, provider) for entry, provider in work_items if provider == LTX_PROVIDER]

    # Process each model as a batch so only one large video model is resident at a time.
    if cog_items:
        cog_pipe = None
        cog_disabled = False
        for entry, _ in cog_items:
            scene_num = int(entry["scene_number"])
            try:
                if cog_disabled:
                    raise RuntimeError("CogVideoX disabled after an earlier model-load or inference failure.")
                if cog_pipe is None:
                    print(f"[Hybrid I2V] Loading {cog_model_id} for {len(cog_items)} environment cutaways...", flush=True)
                    cog_pipe = _load_cogvideox(torch, cog_model_id, cog_quantization)
                _cogvideox_scene(cog_pipe, torch, export_to_video, entry, out_dir, style_suffix, cog_steps)
                actual_providers[str(scene_num)] = COGVIDEOX_PROVIDER
                print(f"[Hybrid I2V] CogVideoX completed scene {scene_num}.", flush=True)
            except Exception as exc:
                print(
                    f"[Hybrid I2V] CogVideoX failed for scene {scene_num} ({type(exc).__name__}); "
                    "falling back to LTX Image-to-Video.",
                    flush=True,
                )
                cog_disabled = True
                if cog_pipe is not None:
                    del cog_pipe
                    cog_pipe = None
                torch.cuda.empty_cache()
                ltx_items.append((entry, LTX_PROVIDER))
        if cog_pipe is not None:
            del cog_pipe
            torch.cuda.empty_cache()

    if ltx_items:
        print(f"[Hybrid I2V] Loading {ltx_model_id} for {len(ltx_items)} character/fallback scenes...", flush=True)
        ltx_pipe = _load_ltx(torch, ltx_model_id)
        for entry, _ in ltx_items:
            scene_num = int(entry["scene_number"])
            _ltx_scene(
                ltx_pipe,
                torch,
                load_image,
                export_to_video,
                entry,
                dataset_dir,
                out_dir,
                style_suffix,
                negative_prompt,
                width,
                height,
                default_frames,
                ltx_steps,
                guidance_scale,
            )
            actual_providers[str(scene_num)] = LTX_PROVIDER
            print(f"[Hybrid I2V] LTX completed scene {scene_num}.", flush=True)
        del ltx_pipe
        torch.cuda.empty_cache()

    expected = {str(int(entry["scene_number"])) for entry in scenes}
    missing = expected - set(actual_providers)
    if missing:
        raise RuntimeError(f"Video generation incomplete; missing scene outputs: {sorted(missing)}")

    video_manifest = {
        "engine": engine,
        "gpu": device_name,
        "vram_gb": round(total_memory_gb, 2),
        "cogvideox_quantization": cog_quantization,
        "providers": actual_providers,
        "provider_counts": {
            provider: sum(1 for used in actual_providers.values() if used == provider)
            for provider in sorted(set(actual_providers.values()))
        },
    }
    (out_dir / "video_manifest.json").write_text(
        json.dumps(video_manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"[Hybrid I2V] Done! Generated {len(actual_providers)} animated clips: {video_manifest['provider_counts']}", flush=True)


if __name__ == "__main__":
    main()
