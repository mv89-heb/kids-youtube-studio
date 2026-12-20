import React from "react";
import { interpolate, useCurrentFrame } from "remotion";
import { SceneEnvironment } from "../types";

export const DynamicShadows: React.FC<{
  characterXRatio: number;
  jumpOffsetPx: number;
  environment: SceneEnvironment;
  sceneDurationFrames: number;
}> = ({ characterXRatio, jumpOffsetPx, environment, sceneDurationFrames }) => {
  const frame = useCurrentFrame();
  const progress = Math.min(1, frame / Math.max(1, sceneDurationFrames - 1));
  const sunAngle = interpolate(progress, [0, 1], [environment.sun_angle.from, environment.sun_angle.to]);
  const lampGlow = interpolate(progress, [0, 1], [environment.indoor_lamp.from, environment.indoor_lamp.to]);

  const cx = characterXRatio * 1920;
  // Shadow leans opposite to sun angle and shrinks gently when character jumps
  const shiftX = interpolate(sunAngle, [-20, 45], [-46, 46], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const jumpScale = Math.max(0.58, 1.0 - jumpOffsetPx / 180);
  const opacity = Math.min(0.42, 0.24 + lampGlow * 0.12);

  return (
    <svg
      viewBox="0 0 1920 1080"
      style={{ position: "absolute", inset: 0, width: "100%", height: "100%", pointerEvents: "none" }}
    >
      <ellipse
        cx={cx + shiftX}
        cy={922}
        rx={118 * jumpScale}
        ry={26 * jumpScale}
        fill="#1E293B"
        opacity={opacity}
      />
    </svg>
  );
};
