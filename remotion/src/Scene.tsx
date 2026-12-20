import React from "react";
import { AbsoluteFill, Audio, Sequence, interpolate, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { DialogueItem, EpisodeScene, LipSyncState } from "./types";
import { SkyAndCelestial } from "./components/SkyAndCelestial";
import { MidgroundParallax } from "./components/MidgroundParallax";
import { RoomInterior } from "./components/RoomInterior";
import { DynamicShadows } from "./components/DynamicShadows";
import { NumiRig } from "./components/NumiRig";
import { ForegroundParticles } from "./components/ForegroundParticles";
import { AtmosphereOverlay } from "./components/AtmosphereOverlay";
import { Subtitles } from "./components/Subtitles";

export function getSceneDurationFrames(scene: EpisodeScene, fps: number): number {
  if (scene.duration_ms && scene.duration_ms > 0) {
    return Math.max(fps, Math.round((scene.duration_ms / 1000) * fps));
  }
  const totalMs = (scene.dialogues || []).reduce((acc, d) => acc + Math.max(1200, d.duration_ms || 3000) + 320, 400);
  return Math.max(fps * 2, Math.round((totalMs / 1000) * fps));
}

export const Scene: React.FC<{
  scene: EpisodeScene;
  showSubtitles?: boolean;
}> = ({ scene, showSubtitles = false }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const sceneFrames = getSceneDurationFrames(scene, fps);
  const progress = Math.min(1, frame / Math.max(1, sceneFrames - 1));

  // Build dialogue timeline inside this scene
  let cursorMs = 200;
  const timedDialogues: Array<DialogueItem & { startFrame: number; endFrame: number }> = (scene.dialogues || []).map(
    (d) => {
      const startMs = d.start_ms !== undefined ? d.start_ms : cursorMs;
      const durMs = Math.max(800, d.duration_ms || 3000);
      const startFrame = Math.round((startMs / 1000) * fps);
      const endFrame = Math.round(((startMs + durMs) / 1000) * fps);
      cursorMs = startMs + durMs + 320;
      return { ...d, startFrame, endFrame };
    }
  );

  const activeDialogue =
    timedDialogues.find((d) => frame >= d.startFrame && frame <= d.endFrame) ||
    timedDialogues[timedDialogues.length - 1];

  // Smooth character X interpolation across the active dialogue beat
  let charX = 0.5;
  let lipSync: LipSyncState = "closed";
  if (activeDialogue) {
    const beatFrames = Math.max(1, activeDialogue.endFrame - activeDialogue.startFrame);
    const localFrame = Math.max(0, Math.min(beatFrames, frame - activeDialogue.startFrame));
    const beatProg = localFrame / beatFrames;
    charX = interpolate(beatProg, [0, 1], [activeDialogue.from_x ?? 0.5, activeDialogue.to_x ?? 0.5]);

    const inSpeech = frame >= activeDialogue.startFrame && frame <= activeDialogue.endFrame;
    if (inSpeech) {
      if (activeDialogue.lip_sync && activeDialogue.lip_sync.length > 0) {
        const idx = Math.min(
          activeDialogue.lip_sync.length - 1,
          Math.floor(beatProg * activeDialogue.lip_sync.length)
        );
        lipSync = activeDialogue.lip_sync[idx];
      } else {
        // Gentle fallback speech rhythm when previewing without audio envelope
        lipSync = frame % 6 < 2 ? "open" : frame % 6 < 4 ? "half" : "closed";
      }
    }
  }

  // Smooth camera zoom + focus
  const zoom = interpolate(progress, [0, 1], [scene.camera.zoom_from ?? 1.0, scene.camera.zoom_to ?? 1.06]);
  const originX = `${Math.round((scene.camera.focus_x ?? 0.5) * 100)}%`;
  const originY = `${Math.round((scene.camera.focus_y ?? 0.55) * 100)}%`;

  const facingLeft = activeDialogue ? (activeDialogue.to_x ?? 0.5) < (activeDialogue.from_x ?? 0.5) : false;
  const jumpOffset = activeDialogue && (activeDialogue.action === "jump" || activeDialogue.action === "celebrate") ? 45 : 0;

  return (
    <AbsoluteFill style={{ backgroundColor: "#0F172A", overflow: "hidden" }}>
      {/* 7-Layer Living World inside smooth camera transform */}
      <div
        style={{
          position: "absolute",
          inset: 0,
          transform: `scale(${zoom})`,
          transformOrigin: `${originX} ${originY}`,
        }}
      >
        <SkyAndCelestial environment={scene.environment} sceneDurationFrames={sceneFrames} />
        <MidgroundParallax background={scene.background} environment={scene.environment} />
        <RoomInterior
          background={scene.background}
          environment={scene.environment}
          sceneDurationFrames={sceneFrames}
        />
        <DynamicShadows
          characterXRatio={charX}
          jumpOffsetPx={jumpOffset}
          environment={scene.environment}
          sceneDurationFrames={sceneFrames}
        />
        <NumiRig
          xRatio={charX}
          action={activeDialogue?.action ?? "idle"}
          emotion={activeDialogue?.emotion ?? "calm"}
          lipSync={lipSync}
          windStrength={scene.environment.wind_strength}
          facingLeft={facingLeft}
          speaker={activeDialogue?.speaker ?? "numi"}
        />
        <ForegroundParticles environment={scene.environment} />
        <AtmosphereOverlay environment={scene.environment} sceneDurationFrames={sceneFrames} />
      </div>

      {/* Synchronized Hebrew Dialogue Audio Tracks */}
      {timedDialogues.map(
        (d, idx) =>
          d.audio_file && (
            <Sequence key={idx} from={d.startFrame} durationInFrames={Math.max(1, d.endFrame - d.startFrame + 6)}>
              <Audio src={staticFile(d.audio_file)} />
            </Sequence>
          )
      )}

      {/* Optional Hebrew RTL Subtitles */}
      <Subtitles
        text={activeDialogue && frame >= activeDialogue.startFrame && frame <= activeDialogue.endFrame ? activeDialogue.text : ""}
        visible={Boolean(showSubtitles)}
      />
    </AbsoluteFill>
  );
};
