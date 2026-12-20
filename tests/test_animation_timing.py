import math
import shutil
import struct
import wave

import pytest

from app.animation_timing import Camera, action_envelope, blend_camera, blink_level, smoothstep
from app.sound_design import build_scene_dialogue_audio, dialogue_pause, effect_offset


def test_gesture_has_preparation_and_release():
    assert smoothstep(-1) == 0
    assert smoothstep(2) == 1
    assert action_envelope(0.1, 2)[0] > 0.9
    assert action_envelope(1, 2)[1] == 1
    assert action_envelope(2, 2)[1] == 0


def test_camera_eases_and_blinks_are_bounded():
    a, b = Camera(1, 640, 360), Camera(1.4, 900, 400)
    assert blend_camera(a, b, 0) == a
    assert blend_camera(a, b, 1) == b
    assert 1 < blend_camera(a, b, 0.15).zoom < 1.4
    levels = [blink_level(i / 24, 0) for i in range(240)]
    assert set(levels) == {0, 1, 2}
    assert levels != [blink_level(i / 24, 1) for i in range(240)]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg is not installed")
def test_dialogue_mix_uses_reaction_pauses(tmp_path):
    paths = []
    for i in range(2):
        path = tmp_path / f"voice{i}.wav"
        with wave.open(str(path), "wb") as wav:
            wav.setparams((1, 2, 44100, 0, "NONE", "not compressed"))
            wav.writeframes(b"".join(struct.pack("<h", int(3000 * math.sin(n * 0.06))) for n in range(22050)))
        paths.append(path)
    out, intervals, duration = build_scene_dialogue_audio(
        paths, [0.5, 0.5], ["pop", "none"], tmp_path / "mix.wav", tmp_path,
        "ffmpeg", beat_speakers=["hero", "mom"], beat_emotions=["calm", "happy"],
    )
    assert out.is_file()
    assert intervals[0][0] == pytest.approx(0.12)
    assert intervals[1][0] - intervals[0][1] == pytest.approx(dialogue_pause("hero", "mom", "calm"))
    assert duration > intervals[-1][1]
    assert effect_offset("boing") > 0
