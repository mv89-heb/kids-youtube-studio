import shutil
import subprocess

import pytest

from app.cinematic_edit import bridge_clips, bridge_scene
from app.pipeline import CinematicDirection, Scene


def test_scene_direction_defaults_and_validation():
    scene = Scene(scene_number=1, narration_he='שלום', image_prompt_en='A garden')
    assert scene.cinematic_direction == CinematicDirection()
    with pytest.raises(ValueError):
        CinematicDirection(camera_move='teleport')


def test_bridge_rejects_mismatched_durations(tmp_path):
    with pytest.raises(ValueError):
        bridge_clips([tmp_path/'a.mp4'], tmp_path, 'ffmpeg', [])


@pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'), reason='FFmpeg unavailable')
def test_bridge_preserves_incoming_duration_and_audio(tmp_path):
    ffmpeg = shutil.which('ffmpeg')
    clips = []
    for color in ('red', 'blue'):
        path = tmp_path/f'{color}.mp4'
        subprocess.run([ffmpeg, '-y', '-loglevel', 'error', '-f', 'lavfi', '-i',
                        f'color=c={color}:s=320x180:r=24:d=1', '-f', 'lavfi', '-i',
                        'sine=frequency=440:duration=1', '-c:v', 'libx264', '-pix_fmt', 'yuv420p',
                        '-c:a', 'aac', '-shortest', str(path)], check=True)
        clips.append(path)
    out = tmp_path/'bridge.mp4'
    bridge_scene(*clips, out, ffmpeg, 1.0, 1.0)
    info = subprocess.check_output(['ffprobe', '-v', 'error', '-show_entries',
                                    'format=duration:stream=codec_type', '-of', 'json', str(out)], text=True)
    import json
    info = json.loads(info)
    assert abs(float(info['format']['duration']) - 1.0) < 0.09
    assert {s['codec_type'] for s in info['streams']} == {'video', 'audio'}
