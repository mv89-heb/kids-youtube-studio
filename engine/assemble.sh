#!/usr/bin/env bash
# Fast lossless FFmpeg concatenation of parallel GitHub Actions Matrix MP4 chunks.
set -euo pipefail

CHUNKS_DIR="${1:-chunks}"
OUTPUT_MP4="${2:-outputs/final_remotion_episode.mp4}"

mkdir -p "$(dirname "$OUTPUT_MP4")"
LIST_FILE="$(mktemp)"
trap 'rm -f "$LIST_FILE"' EXIT

find "$CHUNKS_DIR" -type f -name 'chunk_*.mp4' | sort | while IFS= read -r f; do
  printf "file '%s'\n" "$(realpath "$f")" >> "$LIST_FILE"
done

if [ ! -s "$LIST_FILE" ]; then
  echo "Error: No chunk_*.mp4 files found under $CHUNKS_DIR" >&2
  exit 1
fi

ffmpeg -y -loglevel error -f concat -safe 0 -i "$LIST_FILE" -c copy -movflags +faststart "$OUTPUT_MP4"
echo "Assembled $OUTPUT_MP4 successfully ($(stat -c%s "$OUTPUT_MP4" 2>/dev/null || wc -c < "$OUTPUT_MP4") bytes)."
