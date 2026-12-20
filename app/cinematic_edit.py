"""Visual-only scene bridges that preserve the episode's dialogue timeline."""

from pathlib import Path
import subprocess


def bridge_scene(previous: Path, current: Path, output: Path, ffmpeg: str,
                 previous_duration: float, current_duration: float,
                 fps: int = 24, transition: float = 0.42) -> Path:
    """Blend the moving tail of one shot into the next without moving audio cues.

    The incoming clip keeps its original duration and audio stream. Very short
    clips are left untouched by the caller.
    """
    duration = min(transition, previous_duration * 0.25, current_duration * 0.25)
    if duration < 2 / fps:
        raise ValueError("Clips are too short for a visual bridge")
    tail = min(previous_duration, duration + 3 / fps)
    seek = max(0.0, previous_duration - tail)
    filters = (
        f"[0:v]fps={fps},settb=AVTB,setpts=PTS-STARTPTS,format=yuv420p[a];"
        f"[1:v]fps={fps},settb=AVTB,setpts=PTS-STARTPTS,format=yuv420p[b];"
        f"[a][b]xfade=transition=fade:duration={duration:.4f}:offset=0[v]"
    )
    cmd = [ffmpeg, '-y', '-loglevel', 'error', '-ss', f'{seek:.4f}', '-i', str(previous),
           '-i', str(current), '-filter_complex_threads', '1', '-filter_complex', filters,
           '-map', '[v]', '-map', '1:a:0', '-t', f'{current_duration:.4f}',
           '-c:v', 'libx264', '-preset', 'superfast', '-crf', '22', '-pix_fmt', 'yuv420p',
           '-threads', '2', '-c:a', 'copy', '-movflags', '+faststart', str(output)]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f'Visual bridge failed: {result.stderr[-600:]}')
    return output


def bridge_clips(clips: list[Path], work_dir: Path, ffmpeg: str,
                 durations: list[float]) -> list[Path]:
    """Keep every clip's duration, including intro and outro when supplied."""
    if len(clips) != len(durations):
        raise ValueError('Each clip needs a duration')
    result = clips[:1]
    for i in range(1, len(clips)):
        if min(durations[i - 1], durations[i]) < 0.35:
            result.append(clips[i])
            continue
        out = work_dir / f'cinematic_bridge_{i:03d}.mp4'
        result.append(bridge_scene(clips[i - 1], clips[i], out, ffmpeg,
                                   durations[i - 1], durations[i]))
    return result
