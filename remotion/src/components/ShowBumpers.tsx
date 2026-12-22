import React from "react";
import {AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig} from "remotion";

interface BumperProps {
  kind: "intro" | "outro";
  title: string;
  durationFrames: number;
}

const STARS = [
  {x: 190, y: 180, r: 9, d: 0},
  {x: 420, y: 120, r: 6, d: 8},
  {x: 1510, y: 165, r: 10, d: 4},
  {x: 1710, y: 270, r: 7, d: 12},
  {x: 290, y: 780, r: 8, d: 6},
  {x: 1610, y: 810, r: 9, d: 10},
  {x: 960, y: 115, r: 7, d: 14},
];

export const ShowBumper: React.FC<BumperProps> = ({kind, title, durationFrames}) => {
  const frame = useCurrentFrame();
  const {fps} = useVideoConfig();

  const enter = spring({
    frame,
    fps,
    config: {damping: 14, stiffness: 120},
  });

  const fadeOutStart = Math.max(1, durationFrames - Math.round(fps * 0.45));
  const opacity = interpolate(
    frame,
    [0, Math.max(1, Math.round(fps * 0.35)), fadeOutStart, Math.max(fadeOutStart + 1, durationFrames)],
    [0, 1, 1, 0],
    {extrapolateLeft: "clamp", extrapolateRight: "clamp"}
  );

  const scale = 0.92 + 0.08 * enter;
  const heading = kind === "intro" ? "עולם הקטנטנים" : "לילה טוב וחלומות מתוקים!";
  const subtitle =
    kind === "intro"
      ? title
      : "אהבתם את הסיפור? הירשמו לערוץ לפרקים חדשים בכל שבוע ✨";

  return (
    <AbsoluteFill
      style={{
        opacity,
        background:
          kind === "intro"
            ? "radial-gradient(circle at 50% 35%, #243763 0%, #121B33 60%, #0A0F1F 100%)"
            : "radial-gradient(circle at 50% 40%, #262A56 0%, #141933 62%, #090D1A 100%)",
        justifyContent: "center",
        alignItems: "center",
        direction: "rtl",
        fontFamily: '"Heebo", "Noto Sans Hebrew", "Segoe UI", sans-serif',
      }}
    >
      <svg
        viewBox="0 0 1920 1080"
        style={{position: "absolute", inset: 0, width: "100%", height: "100%", pointerEvents: "none"}}
      >
        {STARS.map((s, idx) => {
          const twinkle = 0.45 + 0.55 * Math.sin((frame + s.d * 4) * 0.12);
          const floatY = Math.sin((frame + idx * 17) * 0.05) * 10;
          return (
            <g key={idx} transform={`translate(${s.x}, ${s.y + floatY})`} opacity={twinkle}>
              <circle r={s.r * 2.2} fill="#FFE28A" opacity={0.18} />
              <circle r={s.r} fill="#FFF3C4" />
            </g>
          );
        })}
        <circle cx={1560} cy={220} r={66} fill="#FFE8A3" opacity={0.9} />
        <circle cx={1534} cy={205} r={58} fill={kind === "intro" ? "#1A294E" : "#1D2246"} />
      </svg>

      <div
        style={{
          transform: `scale(${scale})`,
          textAlign: "center",
          padding: "46px 76px",
          borderRadius: 36,
          background: "rgba(15, 23, 42, 0.56)",
          border: "3px solid rgba(255, 228, 148, 0.42)",
          boxShadow: "0 24px 70px rgba(0, 0, 0, 0.42)",
          maxWidth: 1380,
        }}
      >
        <div
          style={{
            display: "inline-block",
            padding: "8px 26px",
            borderRadius: 999,
            background: "rgba(99, 102, 241, 0.28)",
            border: "1.5px solid rgba(165, 180, 252, 0.55)",
            color: "#E0E7FF",
            fontSize: 30,
            fontWeight: 700,
            marginBottom: 22,
          }}
        >
          {kind === "intro" ? "✨ פרק חדש ✨" : "🌙 להתראות בפרק הבא"}
        </div>
        <div
          style={{
            fontSize: kind === "intro" ? 92 : 76,
            fontWeight: 800,
            color: "#FFF4CC",
            textShadow: "0 6px 24px rgba(0, 0, 0, 0.45)",
            lineHeight: 1.15,
            marginBottom: 20,
          }}
        >
          {heading}
        </div>
        <div
          style={{
            fontSize: 42,
            fontWeight: 600,
            color: "#DBEAFE",
            lineHeight: 1.35,
          }}
        >
          {subtitle}
        </div>
      </div>
    </AbsoluteFill>
  );
};
