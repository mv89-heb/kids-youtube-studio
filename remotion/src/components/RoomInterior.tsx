import React from "react";
import { interpolate, useCurrentFrame } from "remotion";
import { BackgroundKind, SceneEnvironment } from "../types";
import { useWind } from "../hooks/useWind";

export const RoomInterior: React.FC<{
  background: BackgroundKind;
  environment: SceneEnvironment;
  sceneDurationFrames: number;
}> = ({ background, environment, sceneDurationFrames }) => {
  const frame = useCurrentFrame();
  const wind = useWind(environment.wind_strength);

  if (background !== "bedroom_window" && background !== "cozy_living_room") {
    return null;
  }

  const progress = Math.min(1, frame / Math.max(1, sceneDurationFrames - 1));
  const lampGlow = interpolate(progress, [0, 1], [environment.indoor_lamp.from, environment.indoor_lamp.to]);
  const curtainSkew = wind.angleDeg(7.5, 0.6);

  return (
    <svg
      viewBox="0 0 1920 1080"
      style={{ position: "absolute", inset: 0, width: "100%", height: "100%" }}
    >
      <defs>
        {/* Cutout mask so the bedroom window is truly transparent to the live sky & trees behind */}
        <mask id="windowCutoutMask">
          <rect width="1920" height="1080" fill="white" />
          <rect x={540} y={120} width={840} height={470} rx={24} fill="black" />
        </mask>
        <radialGradient id="lampHalo" cx="50%" cy="50%" r="50%">
          <stop offset="0%" stopColor="#FFE599" stopOpacity={0.78 * lampGlow} />
          <stop offset="55%" stopColor="#FFD27A" stopOpacity={0.32 * lampGlow} />
          <stop offset="100%" stopColor="#FFD27A" stopOpacity={0} />
        </radialGradient>
      </defs>

      {/* Cozy pastel room wall with transparent window opening */}
      <g mask="url(#windowCutoutMask)">
        <rect width="1920" height="760" fill={background === "bedroom_window" ? "#F4E8D6" : "#EAE2D3"} />
        {/* Warm wooden baseboard & floor */}
        <rect x={0} y={735} width={1920} height={28} fill="#D5B692" />
        <rect x={0} y={760} width={1920} height={320} fill="#C9A27A" />
        {/* Soft round pastel rug */}
        <ellipse cx={960} cy={925} rx={520} ry={95} fill="#E7C2A8" stroke="#D2A485" strokeWidth={8} />
      </g>

      {/* Window frame + mullions */}
      <rect
        x={540}
        y={120}
        width={840}
        height={470}
        rx={24}
        fill="none"
        stroke="#C79F73"
        strokeWidth={18}
      />
      <line x1={960} y1={120} x2={960} y2={590} stroke="#C79F73" strokeWidth={12} />
      <line x1={540} y1={355} x2={1380} y2={355} stroke="#C79F73" strokeWidth={12} />
      <rect x={515} y={585} width={890} height={26} rx={10} fill="#D8B388" stroke="#A67E53" strokeWidth={4} />

      {/* Gently swaying curtains driven by global useWind */}
      <g transform={`translate(540, 110) skewX(${curtainSkew})`}>
        <path d="M-20,0 L125,0 Q105,260 140,520 L-20,520 Z" fill="#9BBFE0" stroke="#6E94B8" strokeWidth={5} />
      </g>
      <g transform={`translate(1380, 110) skewX(${curtainSkew * 0.85})`}>
        <path d="M20,0 L-125,0 Q-105,260 -140,520 L20,520 Z" fill="#9BBFE0" stroke="#6E94B8" strokeWidth={5} />
      </g>

      {/* Bedside table + Night Lamp that warms up automatically when indoor_lamp increases */}
      <g transform="translate(1520, 625)">
        <rect x={-70} y={70} width={140} height={150} rx={14} fill="#BA8E63" stroke="#8A6440" strokeWidth={5} />
        <rect x={-52} y={96} width={104} height={42} rx={8} fill="#CFA57A" />
        <circle cx={0} cy={117} r={7} fill="#8A6440" />
        {/* Lamp stand & shade */}
        <rect x={-10} y={10} width={20} height={62} rx={6} fill="#7B6B5E" />
        <polygon
          points="-48,16 48,16 32,-48 -32,-48"
          fill={lampGlow > 0.15 ? "#FFE8A8" : "#E8DCCB"}
          stroke="#9E825C"
          strokeWidth={5}
        />
        {lampGlow > 0.02 && <circle cx={0} cy={-12} r={340} fill="url(#lampHalo)" />}
      </g>
    </svg>
  );
};
