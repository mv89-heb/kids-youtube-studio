#!/usr/bin/env bash
# Fast FFmpeg concatenation of parallel GitHub Actions Matrix MP4 chunks
# with optional broadcast color grade + YouTube -14 LUFS audio mastering ($0).
set -euo pipefail

CHUNKS_DIR="${1:-chunks}"
OUTPUT_MP4="${2:-outputs/final_remotion_episode.mp4}"
STUDIO_MASTERING="${3:-true}"

mkdir -p "$(dirname "$OUTPUT_MP4")"
LIST_FILE="$(mktemp)"
RAW_MP4="${OUTPUT_MP4%.mp4}_raw.mp4"
trap 'rm -f "$LIST_FILE" "$RAW_MP4"' EXIT

find "$CHUNKS_DIR" -type f -name 'chunk_*.mp4' | sort | while IFS= read -r f; do
  printf "file '%s'\n" "$(realpath "$f")" >> "$LIST_FILE"
done

if [ ! -s "$LIST_FILE" ]; then
  echo "Error: No chunk_*.mp4 files found under $CHUNKS_DIR" >&2
  exit 1
fi

if [ "$STUDIO_MASTERING" = "true" ]; then
  ffmpeg -y -loglevel error -f concat -safe 0 -i "$LIST_FILE" -c copy "$RAW_MP4"
  ffmpeg -y -loglevel error -i "$RAW_MP4" \
    -vf "eq=contrast=1.05:saturation=1.10:gamma=1.02,colorbalance=rs=0.02:gs=0.01:bs=-0.015:rm=0.015:bm=-0.01,vignette=PI/7,format=yuv420p" \
    -af "loudnorm=I=-14:TP=-1.5:LRA=11" \
    -c:v libx264 -preset fast -crf 21 -pix_fmt yuv420p \
    -c:a aac -ar 44100 -ac 2 -b:a 160k \
    -movflags +faststart "$OUTPUT_MP4"
  echo "Assembled & mastered $OUTPUT_MP4 successfully ($(stat -c%s "$OUTPUT_MP4" 2>/dev/null || wc -c < "$OUTPUT_MP4") bytes)."
else
  ffmpeg -y -loglevel error -f concat -safe 0 -i "$LIST_FILE" -c copy -movflags +faststart "$OUTPUT_MP4"
  echo "Assembled $OUTPUT_MP4 successfully ($(stat -c%s "$OUTPUT_MP4" 2>/dev/null || wc -c < "$OUTPUT_MP4") bytes)."
fi
