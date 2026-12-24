#!/usr/bin/env python3
"""Automatic video QA for kids-youtube-studio output ($0, local ffmpeg only).

Checks, without any paid service:
- container/streams: video + audio present, resolution, fps, duration
- continuity/sync: audio vs video duration drift
- motion: frozen segments reported by ffmpeg `freezedetect`
- narration presence: long silences reported by ffmpeg `silencedetect`

Usage: python3 scripts/video_quality_check.py episode.mp4 [--json]
Exit code 0 = pass, 1 = issues found, 2 = could not probe.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field


@dataclass
class QaReport:
    path: str
    ok: bool = True
    issues: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    facts: dict = field(default_factory=dict)

    def fail(self, msg: str) -> None:
        self.ok = False
        self.issues.append(msg)

    def to_dict(self) -> dict:
        return {"path": self.path, "ok": self.ok, "issues": self.issues,
                "warnings": self.warnings, "facts": self.facts}


def _fps(stream: dict) -> float:
    raw = stream.get("avg_frame_rate") or stream.get("r_frame_rate") or "0/1"
    try:
        num, den = raw.split("/")
        return float(num) / float(den) if float(den) else 0.0
    except (ValueError, ZeroDivisionError):
        return 0.0


def analyze_probe(probe: dict, *, min_duration_s: float = 5.0,
                  max_av_drift_s: float = 0.5) -> QaReport:
    """Pure check over ffprobe JSON (unit-testable, no ffmpeg needed)."""
    report = QaReport(path=probe.get("format", {}).get("filename", ""))
    streams = probe.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if video is None:
        report.fail("אין זרם וידאו")
        return report
    if audio is None:
        report.fail("אין זרם אודיו (קריינות חסרה?)")
    width, height = int(video.get("width", 0)), int(video.get("height", 0))
    fps = _fps(video)
    v_dur = float(video.get("duration") or probe.get("format", {}).get("duration") or 0)
    a_dur = float(audio.get("duration") or 0) if audio else 0.0
    report.facts.update({"width": width, "height": height, "fps": round(fps, 2),
                         "video_duration_s": round(v_dur, 2),
                         "audio_duration_s": round(a_dur, 2)})
    if width < 640 or height < 360:
        report.fail(f"רזולוציה נמוכה: {width}x{height}")
    if fps and fps < 12:
        report.warnings.append(f"קצב פריימים נמוך: {fps:.1f}fps — תנועה עלולה להיראות מקוטעת")
    if v_dur < min_duration_s:
        report.fail(f"סרטון קצר מדי: {v_dur:.1f} שניות")
    if audio and a_dur and abs(v_dur - a_dur) > max_av_drift_s:
        report.fail(f"חוסר סנכרון אודיו-וידאו: הפרש {abs(v_dur - a_dur):.2f} שניות")
    return report


def parse_freeze_log(log: str) -> list[dict]:
    """Extract frozen segments from ffmpeg freezedetect stderr."""
    starts = [float(m) for m in re.findall(r"freeze_start: ([\d.]+)", log)]
    ends = [float(m) for m in re.findall(r"freeze_end: ([\d.]+)", log)]
    durations = [float(m) for m in re.findall(r"freeze_duration: ([\d.]+)", log)]
    segments = []
    for i, start in enumerate(starts):
        segments.append({"start": start,
                         "end": ends[i] if i < len(ends) else None,
                         "duration": durations[i] if i < len(durations) else None})
    return segments


def parse_silence_log(log: str) -> list[dict]:
    starts = [float(m) for m in re.findall(r"silence_start: ([\d.]+)", log)]
    durations = [float(m) for m in re.findall(r"silence_duration: ([\d.]+)", log)]
    return [{"start": s, "duration": durations[i] if i < len(durations) else None}
            for i, s in enumerate(starts)]


def apply_motion_and_silence(report: QaReport, freeze_log: str, silence_log: str,
                             *, max_freeze_s: float = 4.0,
                             max_silence_s: float = 5.0) -> QaReport:
    freezes = parse_freeze_log(freeze_log)
    silences = parse_silence_log(silence_log)
    report.facts["frozen_segments"] = freezes
    report.facts["silent_segments"] = silences
    total = report.facts.get("video_duration_s") or 0
    frozen_total = sum(f["duration"] or 0 for f in freezes)
    if total and frozen_total / total > 0.5:
        report.fail(f"יותר מחצי מהסרטון קפוא ({frozen_total:.1f}/{total:.1f} שניות) — אין תנועה אמיתית")
    for f in freezes:
        if (f["duration"] or 0) > max_freeze_s:
            report.warnings.append(f"קטע קפוא של {f['duration']:.1f} שניות החל מ-{f['start']:.1f}")
    for s in silences:
        if (s["duration"] or 0) > max_silence_s:
            report.warnings.append(f"שקט של {s['duration']:.1f} שניות החל מ-{s['start']:.1f} — קריינות חסרה?")
    return report


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=600)


def check_file(path: str) -> QaReport:
    probe_run = _run(["ffprobe", "-v", "error", "-show_streams", "-show_format",
                      "-of", "json", path])
    if probe_run.returncode != 0:
        report = QaReport(path=path)
        report.fail(f"ffprobe נכשל: {probe_run.stderr.strip()[:200]}")
        return report
    report = analyze_probe(json.loads(probe_run.stdout))
    report.path = path
    freeze = _run(["ffmpeg", "-i", path, "-vf", "freezedetect=n=-60dB:d=2",
                   "-map", "0:v:0", "-f", "null", "-"])
    silence = _run(["ffmpeg", "-i", path, "-af", "silencedetect=noise=-50dB:d=2",
                    "-map", "0:a:0", "-f", "null", "-"])
    return apply_motion_and_silence(report, freeze.stderr, silence.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="בדיקת איכות וידאו אוטומטית")
    parser.add_argument("path")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    report = check_file(args.path)
    if args.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(("✅ עבר" if report.ok else "❌ נכשל"), args.path, report.facts)
        for issue in report.issues:
            print("  בעיה:", issue)
        for warning in report.warnings:
            print("  אזהרה:", warning)
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
