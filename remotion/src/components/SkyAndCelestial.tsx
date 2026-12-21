import React from "react";
import { interpolate, interpolateColors, useCurrentFrame, useVideoConfig } from "remotion";
import { SceneEnvironment, TimeOfDay } from "../types";
import { useWind } from "../hooks/useWind";

const SKY_PALETTES: Record<TimeOfDay, { top: string; mid: string; horizon: string }> = {
  sunrise: { top: "#7EA8DE", mid: "#F3B9A4", horizon: "#FFE5B4" },
  day: { top: "#5EB5F2", mid: "#9AD6FA", horizon: "#DFF3FF" },
  sunset: { top: "#53588A", mid: "#E28678", horizon: "#FFCB8E" },
  night: { top: "#101936", mid: "#1F2E5C", horizon: "#36467A" },
};

const STARS = Array.from({ length: 34 }, (_, i) => ({
  x: ((i * 197 + 83) % 1840) + 40,
  y: ((i * 109 + 47) % 440) + 28,
  r: 2 + (i % 3) * 1.4,
  phase: i * 0.73,
}));

export const SkyAndCelestial: React.FC<{
  environment: SceneEnvironment;
  sceneDurationFrames: number;
}> = ({ environment, sceneDurationFrames }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const wind = useWind(environment.wind_strength);
  const progress = Math.min(1, frame / Math.max(1, sceneDurationFrames - 1));
  const t = frame / Math.max(1, fps);

  const fromPal = SKY_PALETTES[environment.time_of_day.from] ?? SKY_PALETTES.day;
  const toPal = SKY_PALETTES[environment.time_of_day.to] ?? SKY_PALETTES.day;

  const topColor = interpolateColors(progress, [0, 1], [fromPal.top, toPal.top]);
  const midColor = interpolateColors(progress, [0, 1], [fromPal.mid, toPal.mid]);
  const horizonColor = interpolateColors(progress, [0, 1], [fromPal.horizon, toPal.horizon]);

  const sunAngle = interpolate(progress, [0, 1], [environment.sun_angle.from, environment.sun_angle.to]);
  // Parabolic arc across 1920x1080 sky
  const sunX = interpolate(sunAngle, [-35, 65], [1480, 380], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const sunY = interpolate(sunAngle, [-20, 45], [640, 145], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const sunOpacity = interpolate(sunAngle, [-12, 5], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  const nightFactor = interpolate(sunAngle, [-10, 6], [1, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const moonY = interpolate(nightFactor, [0, 1], [480, 168]);

  const cloudColor = interpolateColors(nightFactor, [0, 1], ["#FFFDF8", "#7687B8"]);
  const cloudOpacity = interpolate(nightFactor, [0, 1], [0.92, 0.35]);

  return (
    <svg
      viewBox="0 0 1920 1080"
      style={{ position: "absolute", inset: 0, width: "100%", height: "100%" }}
    >
      <defs>
        <linearGradient id="skyGrad" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={topColor} />
          <stop offset="56%" stopColor={midColor} />
          <stop offset="100%" stopColor={horizonColor} />
        </linearGradient>
        <radialGradient id="sunGlow" cx="50%" cy="50%" r="50%">
          <stop offset="0%" stopColor="#FFF7C8" stopOpacity="0.95" />
          <stop offset="55%" stopColor="#FFE194" stopOpacity="0.45" />
          <stop offset="100%" stopColor="#FFE194" stopOpacity="0" />
        </radialGradient>
      </defs>

      <rect width="1920" height="1080" fill="url(#skyGrad)" />

      {/* Twinkling stars appearing smoothly at twilight/night */}
      {nightFactor > 0.02 &&
        STARS.map((star, idx) => {
          const twinkle = 0.45 + 0.55 * Math.sin(t * 2.4 + star.phase);
          return (
            <circle
              key={idx}
              cx={star.x}
              cy={star.y}
              r={star.r}
              fill="#FFF6D6"
              opacity={nightFactor * twinkle}
            />
          );
        })}

      {/* Parabolic Sun */}
      {sunOpacity > 0.01 && (
        <g opacity={sunOpacity}>
          <circle cx={sunX} cy={sunY} r={165} fill="url(#sunGlow)" />
          <circle cx={sunX} cy={sunY} r={66} fill="#FFF5C0" />
        </g>
      )}

      {/* Crescent Moon rising gently at night */}
      {nightFactor > 0.05 && (
        <g opacity={nightFactor} transform={`translate(1420, ${moonY})`}>
          <circle cx={0} cy={0} r={54} fill="#FFF3C2" />
          <circle cx={20} cy={-10} r={48} fill={topColor} />
        </g>
      )}

      {/* Soft wind-drifting clouds */}
      {[
        { x0: 260, y: 170, s: 1.0, spd: 18 },
        { x0: 980, y: 120, s: 1.25, spd: 13 },
        { x0: 1580, y: 210, s: 0.9, spd: 21 },
      ].map((c, idx) => {
        const cx = ((c.x0 + wind.driftX(c.spd)) % 2280) - 180;
        return (
          <g
            key={idx}
            transform={`translate(${cx}, ${c.y}) scale(${c.s})`}
            opacity={cloudOpacity}
          >
            <ellipse cx={0} cy={0} rx={105} ry={38} fill={cloudColor} />
            <ellipse cx={-48} cy={-16} rx={58} ry={34} fill={cloudColor} />
            <ellipse cx={42} cy={-12} rx={64} ry={36} fill={cloudColor} />
          </g>
        );
      })}
    </svg>
  );
};
