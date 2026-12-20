import React from "react";
import { useCurrentFrame, useVideoConfig } from "remotion";
import { ParticleKind, SceneEnvironment } from "../types";
import { useWind } from "../hooks/useWind";

const PARTICLE_SEEDS = Array.from({ length: 48 }, (_, i) => ({
  x0: (i * 197 + 61) % 1920,
  y0: (i * 131 + 43) % 1080,
  size: 4 + (i % 4) * 2.2,
  speed: 0.7 + (i % 5) * 0.22,
  phase: i * 0.87,
}));

export const ForegroundParticles: React.FC<{
  environment: SceneEnvironment;
}> = ({ environment }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const wind = useWind(environment.wind_strength);
  const t = frame / Math.max(1, fps);

  const kinds = new Set<ParticleKind>(environment.ambient_particles || []);
  if (environment.weather === "rain") kinds.add("rain");
  if (environment.weather === "snow") kinds.add("snow");
  if (environment.weather === "autumn_leaves") kinds.add("leaves");

  if (kinds.size === 0) return null;

  return (
    <svg
      viewBox="0 0 1920 1080"
      style={{ position: "absolute", inset: 0, width: "100%", height: "100%", pointerEvents: "none" }}
    >
      {kinds.has("rain") &&
        PARTICLE_SEEDS.map((p, idx) => {
          const rx = (p.x0 + t * (160 + environment.wind_strength * 280)) % 1920;
          const ry = (p.y0 + t * 760 * p.speed) % 1080;
          const slant = 8 + environment.wind_strength * 20;
          return (
            <line
              key={`r-${idx}`}
              x1={rx}
              y1={ry}
              x2={rx - slant}
              y2={ry + 28}
              stroke="#B8DCFA"
              strokeWidth={3}
              strokeLinecap="round"
              opacity={0.55}
            />
          );
        })}

      {kinds.has("snow") &&
        PARTICLE_SEEDS.map((p, idx) => {
          const sx = (p.x0 + wind.driftX(55) + Math.sin(t * 1.8 + p.phase) * 32) % 1920;
          const sy = (p.y0 + t * 140 * p.speed) % 1080;
          return <circle key={`s-${idx}`} cx={sx} cy={sy} r={p.size} fill="#FFFFFF" opacity={0.82} />;
        })}

      {kinds.has("leaves") &&
        PARTICLE_SEEDS.slice(0, 14).map((p, idx) => {
          const lx = (p.x0 + wind.driftX(110 * p.speed)) % 1980 - 30;
          const ly = (p.y0 + t * 65 + Math.sin(t * 2.2 + p.phase) * 36) % 1080;
          const rot = (t * 60 + idx * 45) % 360;
          return (
            <ellipse
              key={`l-${idx}`}
              cx={lx}
              cy={ly}
              rx={14}
              ry={7}
              fill={idx % 2 === 0 ? "#E08955" : "#EBB95E"}
              transform={`rotate(${rot}, ${lx}, ${ly})`}
              opacity={0.88}
            />
          );
        })}

      {kinds.has("fireflies") &&
        PARTICLE_SEEDS.slice(0, 18).map((p, idx) => {
          const fx = (p.x0 + Math.sin(t * 0.9 * p.speed + p.phase) * 48) % 1920;
          const fy = ((p.y0 - t * 24 * p.speed) % 860 + 860) % 860 + 80;
          const pulse = 0.25 + 0.75 * (0.5 + 0.5 * Math.sin(t * 2.8 + p.phase));
          return (
            <g key={`f-${idx}`} opacity={pulse}>
              <circle cx={fx} cy={fy} r={p.size * 2.1} fill="#FFE99A" opacity={0.28} />
              <circle cx={fx} cy={fy} r={p.size * 0.85} fill="#FFF8D6" />
            </g>
          );
        })}

      {kinds.has("drifting_dust") &&
        PARTICLE_SEEDS.slice(0, 16).map((p, idx) => {
          const dx = (p.x0 + wind.driftX(24) + Math.sin(t * 0.8 + p.phase) * 24) % 1920;
          const dy = (p.y0 + Math.cos(t * 0.7 + p.phase) * 22) % 920;
          const alpha = 0.22 + 0.32 * (0.5 + 0.5 * Math.sin(t * 1.9 + p.phase));
          return <circle key={`d-${idx}`} cx={dx} cy={dy} r={p.size * 0.7} fill="#FFF4C8" opacity={alpha} />;
        })}
    </svg>
  );
};
