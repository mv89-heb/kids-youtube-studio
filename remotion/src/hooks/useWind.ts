import { useCurrentFrame, useVideoConfig } from "remotion";

export interface WindSample {
  /** Primary smooth sinusoidal sway in [-1, 1] scaled by windStrength */
  sway: number;
  /** Secondary gust offset for organic non-robotic motion */
  gust: number;
  /** Angle in degrees ready for CSS/SVG rotate() */
  angleDeg: (maxDeg: number, phaseOffset?: number) => number;
  /** Horizontal drift in pixels */
  driftX: (speedPxPerSec: number) => number;
}

/**
 * Global physics-inspired wind hook.
 * Drives trees, grass, curtains, clouds, particles, and character ears/scarf
 * in one unified rhythm so the entire 2D world breathes together.
 */
export function useWind(windStrength: number): WindSample {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const t = frame / Math.max(1, fps);
  const strength = Math.max(0, Math.min(1, windStrength));

  const base = Math.sin(t * 1.65) * 0.72 + Math.sin(t * 3.1 + 0.8) * 0.28;
  const gust = 0.5 + 0.5 * Math.sin(t * 0.55 + 1.2);
  const sway = base * strength * (0.65 + 0.35 * gust);

  return {
    sway,
    gust: gust * strength,
    angleDeg: (maxDeg: number, phaseOffset = 0) => {
      const local =
        Math.sin(t * 1.65 + phaseOffset) * 0.72 +
        Math.sin(t * 3.1 + phaseOffset * 1.4 + 0.8) * 0.28;
      return local * strength * maxDeg * (0.65 + 0.35 * gust);
    },
    driftX: (speedPxPerSec: number) => t * speedPxPerSec * (0.25 + strength * 0.95),
  };
}
