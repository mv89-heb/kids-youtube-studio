"""Kaggle Free GPU Kernel: Image-to-Video Animation for kids-youtube-studio ($0).

Runs on Kaggle's free NVIDIA T4/P100 GPU, subject to Kaggle's variable weekly GPU
quota (up to 30 hours, sometimes higher depending on demand), using Lightricks
LTX-Video 0.9.5 to turn each 16:9 keyframe into an animated MP4 clip.

License note: the 0.9.5 model weights use the Open RAIL-M license, not Apache 2.0.
Commercial use is permitted subject to the license's use restrictions, including
clear disclosure of AI-generated content when distributing outputs. See
https://huggingface.co/Lightricks/LTX-Video-0.9.5 for the model card and license.

Input dataset (mounted automatically by Kaggle under /kaggle/input/<slug>/):
- kit_manifest.json
- scene_001.jpg, scene_002.jpg, ...

Output (saved to /kaggle/working/animated/):
- scene_001.mp4, scene_002.mp4, ...
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


def _install_deps() -> None:
    subprocess.check_call(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "-q",
            "diffusers>=0.32.2",
            "accelerate",
            "sentencepiece",
            "protobuf",
            "imageio",
            "imageio-ffmpeg",
            "Pillow",
        ]
    )


def _find_manifest() -> Path:
    input_root = Path("/kaggle/input")
    matches = list(input_root.rglob("kit_manifest.json"))
    if not matches:
        raise FileNotFoundError(
            "Could not find kit_manifest.json under /kaggle/input. "
            "Ensure the episode dataset is attached to this Kaggle kernel."
        )
    return matches[0]


def main() -> None:
    _install_deps()

    import torch
    from diffusers import LTXImageToVideoPipeline
    from diffusers.utils import export_to_video, load_image

    manifest_path = _find_manifest()
    dataset_dir = manifest_path.parent
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    scenes = manifest.get("scenes") or []
    if not scenes:
        raise RuntimeError("kit_manifest.json has no scenes.")

    out_dir = Path("/kaggle/working/animated")
    out_dir.mkdir(parents=True, exist_ok=True)

    model_id = os.getenv("KAGGLE_I2V_MODEL", "Lightricks/LTX-Video-0.9.5")
    has_cuda = torch.cuda.is_available()
    cap = torch.cuda.get_device_capability() if has_cuda else (0, 0)
    print(f"[Kaggle I2V] Loading {model_id} on CUDA={has_cuda} cap={cap}...", flush=True)

    # T4 (sm_75) lacks native bf16; use fp16 on sm_<80 and bf16 on Ampere+
    dtype = torch.bfloat16 if (has_cuda and cap[0] >= 8) else torch.float16
    pipe = LTXImageToVideoPipeline.from_pretrained(model_id, torch_dtype=dtype)
    # Sequential CPU offload keeps peak VRAM under ~6GB so T5-XXL + LTX never OOM on 16GB T4
    pipe.enable_sequential_cpu_offload()
    if hasattr(pipe, "vae") and hasattr(pipe.vae, "enable_tiling"):
        pipe.vae.enable_tiling()
    if hasattr(pipe, "vae") and hasattr(pipe.vae, "enable_slicing"):
        pipe.vae.enable_slicing()

    # 768x448 (16:9 divisible by 32) @ 24fps; per-scene frame count matches narration length to avoid ping-pong loops
    width = int(os.getenv("KAGGLE_I2V_WIDTH", "768"))
    height = int(os.getenv("KAGGLE_I2V_HEIGHT", "448"))
    default_frames = int(os.getenv("KAGGLE_I2V_FRAMES", "121"))
    num_steps = int(os.getenv("KAGGLE_I2V_STEPS", "32"))
    guidance_scale = float(os.getenv("KAGGLE_I2V_GUIDANCE", "3.5"))
    i2v_style = os.getenv("KAGGLE_I2V_STYLE", "2d_tv").strip().lower()
    negative_prompt = (
        "static image, frozen background, still frame, slideshow, worst quality, blurry, jittery, "
        "distorted face, extra limbs, morphing, photorealistic, text, watermark, logo, scary, dark horror, abrupt cut"
    )

    style_suffix = (
        "Clean modern 2D cel-shaded children's television animation style: crisp colored outlines, "
        "warm painterly background, lively expressive character acting, natural head turns, blinking, "
        "happy body bounce, gentle camera drift, swaying leaves and soft sunlight."
        if i2v_style == "2d_tv"
        else (
            "Rich lively animation throughout the entire scene: smooth continuous camera movement, "
            "swaying foliage and grass in the breeze, drifting clouds and floating glowing particles, "
            "expressive full-body character motion, vibrant original theatrical-grade children's 3D animated film feel."
        )
    )

    for idx, entry in enumerate(scenes, start=1):
        scene_num = int(entry["scene_number"])
        img_file = dataset_dir / entry["image_file"]
        if not img_file.is_file():
            img_file = dataset_dir / "images" / entry["image_file"]
        if not img_file.is_file():
            print(f"[Kaggle I2V] Skipping scene {scene_num}: missing {entry['image_file']}")
            continue

        # Match LTX frame count (must satisfy (N-1)%8 == 0) to scene narration + 0.45s padding so zero looping is needed
        audio_dur = float(entry.get("audio_duration") or 0.0)
        if audio_dur > 0:
            desired_frames = int(round((audio_dur + 0.45) * 24))
            k = max(10, min(18, int(round((desired_frames - 1) / 8.0))))  # 81..145 frames (3.4s..6.0s)
            num_frames = k * 8 + 1
        else:
            num_frames = default_frames

        raw_motion = (entry.get("motion_prompt_en") or "").strip() or (
            "Smooth lively children's TV animation shot. "
            "The cute sky-blue creature moves happily, waves, blinks warmly, and looks around while the background gently comes alive."
        )
        motion_prompt = f"{raw_motion} {style_suffix}"
        print(f"[Kaggle I2V] Animating scene {idx}/{len(scenes)} (scene_{scene_num:03d}, {num_frames}f @ {width}x{height}, style={i2v_style})...", flush=True)
        image = load_image(str(img_file)).resize((width, height))
        generator = torch.Generator(device="cuda" if has_cuda else "cpu").manual_seed(1000 + scene_num)

        result = pipe(
            image=image,
            prompt=motion_prompt,
            negative_prompt=negative_prompt,
            width=width,
            height=height,
            num_frames=num_frames,
            num_inference_steps=num_steps,
            guidance_scale=guidance_scale,
            generator=generator,
        )
        frames = result.frames[0]
        clip_out = out_dir / f"scene_{scene_num:03d}.mp4"
        export_to_video(frames, str(clip_out), fps=24)
        print(f"[Kaggle I2V] Saved {clip_out} ({clip_out.stat().st_size} bytes)")
        torch.cuda.empty_cache()

    print(f"[Kaggle I2V] Done! Generated {len(list(out_dir.glob('*.mp4')))} animated clips.")


if __name__ == "__main__":
    main()
