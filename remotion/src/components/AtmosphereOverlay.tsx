import React from "react";
import { interpolateColors, useCurrentFrame } from "remotion";
import { SceneEnvironment, TimeOfDay } from "../types";

const TINT_BY_TIME: Record<TimeOfDay, string> = {
  sunrise: "rgba(255, 228, 196, 0.14)",
  day: "rgba(255, 255, 255, 0.0)",
  sunset: "rgba(244, 178, 138, 0.22)",
  night: "rgba(62, 86, 156, 0.36)",
};

/**
 * Unifying color-grade overlay (mix-blend-mode: multiply) rendered over the entire
 * scene including the character so Numi always sits naturally inside the lighting.
 */
export const AtmosphereOverlay: React.FC<{
  environment: SceneEnvironment;
  sceneDurationFrames: number;
}> = ({ environment, sceneDurationFrames }) => {
  const frame = useCurrentFrame();
  const progress = Math.min(1, frame / Math.max(1, sceneDurationFrames - 1));

  const fromTint = TINT_BY_TIME[environment.time_of_day.from] ?? TINT_BY_TIME.day;
  const toTint = TINT_BY_TIME[environment.time_of_day.to] ?? TINT_BY_TIME.day;
  const tint = interpolateColors(progress, [0, 1], [fromTint, toTint]);

  return (
    <div
      style={{
        position: "absolute",
        inset: 0,
        backgroundColor: tint,
        mixBlendMode: "multiply",
        pointerEvents: "none",
      }}
    />
  );
};
