"""Tests for scripts/video_quality_check.py (pure logic, no ffmpeg needed)."""
import importlib.util
import pathlib
import sys

_spec = importlib.util.spec_from_file_location(
    "video_quality_check",
    pathlib.Path(__file__).parent.parent / "scripts" / "video_quality_check.py",
)
qa = importlib.util.module_from_spec(_spec)
sys.modules["video_quality_check"] = qa
_spec.loader.exec_module(qa)


def _probe(v_dur=120.0, a_dur=120.1, width=1920, height=1080, fps="24/1", audio=True):
    streams = [{"codec_type": "video", "width": width, "height": height,
                "avg_frame_rate": fps, "duration": str(v_dur)}]
    if audio:
        streams.append({"codec_type": "audio", "duration": str(a_dur)})
    return {"format": {"filename": "ep.mp4", "duration": str(v_dur)}, "streams": streams}


def test_good_episode_passes():
    report = qa.analyze_probe(_probe())
    assert report.ok and report.facts["fps"] == 24.0


def test_missing_audio_and_drift_fail():
    assert not qa.analyze_probe(_probe(audio=False)).ok
    drift = qa.analyze_probe(_probe(a_dur=110.0))
    assert not drift.ok and any("סנכרון" in i for i in drift.issues)


def test_frozen_majority_fails_and_silence_warns():
    report = qa.analyze_probe(_probe(v_dur=20.0, a_dur=20.0))
    freeze_log = "freeze_start: 1.0\nfreeze_end: 15.0\nfreeze_duration: 14.0\n"
    silence_log = "silence_start: 2.0\nsilence_duration: 8.0\n"
    report = qa.apply_motion_and_silence(report, freeze_log, silence_log)
    assert not report.ok
    assert any("קפוא" in i for i in report.issues)
    assert any("שקט" in w for w in report.warnings)
