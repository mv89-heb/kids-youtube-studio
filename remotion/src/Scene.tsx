import React from "react";
import {AbsoluteFill, Audio, Sequence, staticFile, useCurrentFrame, useVideoConfig} from "remotion";
import {DialogueItem, EpisodeScene, LipSyncState} from "./types";
import {SkyAndCelestial} from "./components/SkyAndCelestial";
import {MidgroundParallax} from "./components/MidgroundParallax";
import {RoomInterior} from "./components/RoomInterior";
import {DynamicShadows} from "./components/DynamicShadows";
import {NumiRig} from "./components/NumiRig";
import {StoryObject, storyProgress} from "./components/StoryObject";
import {ForegroundParticles} from "./components/ForegroundParticles";
import {AtmosphereOverlay} from "./components/AtmosphereOverlay";
import {Subtitles} from "./components/Subtitles";

export function getSceneDurationFrames(scene: EpisodeScene, fps: number): number {
  if (scene.duration_ms && scene.duration_ms > 0) return Math.max(fps, Math.round(scene.duration_ms / 1000 * fps));
  const ms = (scene.dialogues || []).reduce((a,d) => a + Math.max(1200, d.duration_ms || 3000) + 320, 400);
  return Math.max(fps * 2, Math.round(ms / 1000 * fps));
}

const smooth = (n: number) => { const t = Math.max(0, Math.min(1, n)); return t*t*(3-2*t); };
const clampX = (n: number) => Math.max(0.15, Math.min(0.85, n));
type Cast = "numi" | "mom" | "dad" | "friend";
const castOf = (d: DialogueItem): Cast => d.speaker === "narrator" ? "numi" : d.speaker;
const sittingLine = (text: string) => /נשב|לשבת|יושבים|יושבת|יושב/.test(text.normalize("NFD").replace(/[\u0591-\u05C7]/g, ""));
const hasRest = (s?: EpisodeScene) => Boolean(s?.dialogues.some(d => d.action === "breathe" || sittingLine(d.text)));

export const Scene: React.FC<{
  scene: EpisodeScene;
  showSubtitles?: boolean;
  previousScene?: EpisodeScene;
  frameOffset?: number;
  visualOnly?: boolean;
}> = ({scene, showSubtitles = false, previousScene, frameOffset = 0, visualOnly = false}) => {
  const localFrame = useCurrentFrame();
  const frame = localFrame + frameOffset;
  const {fps} = useVideoConfig();
  const sceneFrames = getSceneDurationFrames(scene, fps);
  const progress = Math.min(1, Math.max(0, frame / Math.max(1, sceneFrames - 1)));
  let cursorMs = 200;
  const dialogues = (scene.dialogues || []).map(d => {
    const startMs = d.start_ms ?? cursorMs;
    const durMs = Math.max(800, d.duration_ms || 3000);
    cursorMs = startMs + durMs + 320;
    return {...d, startFrame: Math.round(startMs / 1000 * fps), endFrame: Math.round((startMs + durMs) / 1000 * fps)};
  });
  const active = dialogues.find(d => frame >= d.startFrame && frame <= d.endFrame);
  const sitCue = dialogues.find(d => sittingLine(d.text));
  const breathScene = dialogues.some(d => d.action === "breathe");
  const sitStart = sitCue ? (sitCue.action === "walk" ? sitCue.endFrame - fps * 1.25 : sitCue.startFrame) : 0;
  const seated = sitCue ? smooth((frame - sitStart) / Math.max(1, fps * 1.25))
    : breathScene ? (hasRest(previousScene) ? 1 : 0) : hasRest(previousScene) ? 1 - smooth(frame / Math.max(1, fps * 1.1)) : 0;
  const cast: Cast[] = ["numi"];
  for (const d of dialogues) if (!cast.includes(castOf(d))) cast.push(castOf(d));
  const prop = scene.story_object?.kind !== "none" ? scene.story_object : undefined;
  const propX = prop?.x ?? 0.5;
  const two = cast.length > 1;
  const positions: number[] = cast.length > 2
    ? (cast.length === 3 ? [0.26, 0.74, 0.86] : [0.16, 0.32, 0.70, 0.85])
    : prop
      ? two ? [clampX(propX - 0.22), clampX(propX + 0.22)] : [clampX(propX + (propX >= 0.5 ? -0.19 : 0.19))]
      : two ? [0.32, 0.69] : [0.5];
  const actionProgress = prop ? storyProgress(progress, prop.start, prop.end) : 0;
  const activeSpeakerCast = active ? castOf(active) : undefined;
  const activeSpeakerIdx = activeSpeakerCast ? cast.indexOf(activeSpeakerCast) : -1;
  const activeSpeakerX = activeSpeakerIdx >= 0 ? positions[activeSpeakerIdx] : undefined;

  // Broadcast speaker-driven cinematic framing: gentle punch-in on emotional or close-up beats
  const beatWeight = active
    ? Math.sin(
        Math.max(
          0,
          Math.min(1, (frame - active.startFrame) / Math.max(1, active.endFrame - active.startFrame))
        ) * Math.PI
      )
    : 0;
  const expressivePunch =
    active && ["excited", "surprised", "happy"].includes(active.emotion)
      ? 0.085 * beatWeight
      : two && active && active.action !== "walk"
        ? 0.055 * beatWeight
        : 0;

  const zoomFrom = Math.min(1.22, Math.max(1, scene.camera.zoom_from ?? 1));
  const zoomTo = Math.min(1.22, Math.max(1, scene.camera.zoom_to ?? 1.06));
  const actionZoom = prop?.motion === "fall" ? -0.065 : prop && prop.motion !== "still" ? 0.035 : 0;
  const zoom = Math.min(
    1.28,
    Math.max(1, zoomFrom + (zoomTo - zoomFrom) * smooth(progress) + actionZoom * Math.sin(actionProgress * Math.PI) + expressivePunch)
  );
  const baseFocusX = prop ? (propX + positions[0]) / 2 : (scene.camera.focus_x ?? 0.5);
  const focusX =
    activeSpeakerX !== undefined && expressivePunch > 0.01
      ? baseFocusX * (1 - 0.45 * beatWeight) + activeSpeakerX * (0.45 * beatWeight)
      : baseFocusX;
  const focusY = scene.camera.focus_y ?? (breathScene ? 0.73 : 0.63);
  const transitionFrames = Math.max(1, Math.round(fps * 0.45));
  const previousOpacity = previousScene && localFrame < transitionFrames ? 1 - smooth(localFrame / transitionFrames) : 0;
  return <AbsoluteFill style={{backgroundColor:"#0F172A", overflow:"hidden"}}>
    <div style={{position:"absolute", inset:0, transform:`scale(${zoom})`, transformOrigin:`${focusX*100}% ${focusY*100}%`}}>
      <SkyAndCelestial environment={scene.environment} sceneDurationFrames={sceneFrames}/>
      <MidgroundParallax background={scene.background} environment={scene.environment}/>
      <RoomInterior background={scene.background} environment={scene.environment} sceneDurationFrames={sceneFrames}/>
      {cast.map((c,i) => <DynamicShadows key={c} characterXRatio={positions[i]} jumpOffsetPx={0}
        environment={scene.environment} sceneDurationFrames={sceneFrames}/>)}
      <StoryObject spec={prop} progress={progress}/>
      {cast.map((c,i) => {
        const speaking = active && castOf(active) === c;
        const beat = speaking ? Math.max(0, Math.min(1, (frame-active.startFrame)/Math.max(1,active.endFrame-active.startFrame))) : 0;
        let lip: LipSyncState = "closed";
        if (speaking) {
          const envelope = active.lip_sync;
          lip = envelope?.length ? envelope[Math.min(envelope.length-1, Math.floor(beat*envelope.length))]
            : frame % 6 < 2 ? "open" : frame % 6 < 4 ? "half" : "closed";
        }
        const reach = prop && i === 0 && ["place","build","open","close","water","roll"].includes(prop.motion)
          ? Math.sin(actionProgress * Math.PI) : 0;
        const walk = dialogues.find(d => castOf(d) === c && d.action === "walk");
        const walkEnd = walk && walk === sitCue ? sitStart : walk?.endFrame;
        const walkProgress = walk ? smooth((frame-walk.startFrame)/Math.max(1,(walkEnd ?? walk.endFrame)-walk.startFrame)) : 1;
        const travel = walk ? Math.max(-0.13, Math.min(0.13, walk.from_x-walk.to_x)) * (1-walkProgress) : 0;
        const walking = Boolean(walk && frame >= walk.startFrame && frame <= (walkEnd ?? walk.endFrame));
        const baseX = positions[i];
        const x = clampX(baseX + travel + (prop ? Math.sign(propX - baseX) * 0.055 * reach : 0));
        const lookTargetX = prop && actionProgress > 0.05 && actionProgress < 0.95
          ? propX
          : !speaking && activeSpeakerX !== undefined
            ? activeSpeakerX
            : undefined;
        return <NumiRig key={c} xRatio={x} speaker={c}
          action={walking ? "walk" : speaking && active.action !== "walk" ? active.action : breathScene ? "breathe" : prop ? "inspect" : "idle"}
          emotion={speaking ? active.emotion : prop?.motion === "fall" && actionProgress > 0.2 ? "surprised" : "curious"}
          lipSync={lip} windStrength={scene.environment.wind_strength}
          facingLeft={walking && walk ? walk.to_x < walk.from_x : prop ? x > propX : two && i === 1}
          reachStrength={reach} seated={seated} lookAtX={lookTargetX}/>;
      })}
      <ForegroundParticles environment={scene.environment}/>
      <AtmosphereOverlay environment={scene.environment} sceneDurationFrames={sceneFrames}/>
    </div>
    {!visualOnly && dialogues.map((d,i) => d.audio_file && <Sequence key={i} from={d.startFrame}
      durationInFrames={Math.max(1,d.endFrame-d.startFrame+6)}><Audio src={staticFile(d.audio_file)}/></Sequence>)}
    {!visualOnly && prop?.sfx_file && <Sequence from={Math.round(sceneFrames * (prop.start + (prop.end-prop.start)*0.75))}
      durationInFrames={Math.max(1, Math.round(fps * 1.2))}><Audio src={staticFile(prop.sfx_file)} volume={0.22}/></Sequence>}
    {previousOpacity > 0 && previousScene && <AbsoluteFill style={{opacity:previousOpacity}}>
      <Scene scene={previousScene} visualOnly frameOffset={Math.max(0,getSceneDurationFrames(previousScene,fps)-transitionFrames)+localFrame}/>
    </AbsoluteFill>}
    {!visualOnly && <Subtitles text={active?.text ?? ""} visible={showSubtitles}/>}
  </AbsoluteFill>;
};
