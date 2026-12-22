import React from "react";
import { AbsoluteFill, Audio, Composition, Series, staticFile } from "remotion";
import { EpisodeSpec } from "./types";
import { Scene, getSceneDurationFrames } from "./Scene";
import { ShowBumper } from "./components/ShowBumpers";

export const DEFAULT_EPISODE: EpisodeSpec = {
  episode_id: "ep_001_sunset_bedtime",
  title: "נומי הדובון והשקיעה",
  render_mode: "preview",
  fps: 30,
  resolution: { width: 1920, height: 1080 },
  show_subtitles: true,
  scenes: [
    {
      scene_id: "sc_01",
      background: "bedroom_window",
      camera: { zoom_from: 1.0, zoom_to: 1.08, focus_x: 0.5 },
      environment: {
        time_of_day: { from: "sunset", to: "night" },
        weather: "windy_light",
        wind_strength: 0.55,
        sun_angle: { from: 15, to: -15 },
        indoor_lamp: { from: 0.0, to: 1.0 },
        ambient_particles: ["fireflies", "drifting_dust"],
      },
      dialogues: [
        {
          speaker: "numi",
          voice: "Sulafat",
          text: "תִּרְאוּ אֵיךְ הַשֶּׁמֶשׁ שׁוֹקַעַת וְהָרוּחַ מְסַפֶּרֶת סִפּוּר עַל הַלַּיְלָה.",
          emotion: "calm",
          action: "wave",
          from_x: 0.36,
          to_x: 0.5,
          duration_ms: 4800,
        },
      ],
    },
  ],
};

export const EpisodeComposition: React.FC<{ episode: EpisodeSpec; chunkStart?: number; chunkEnd?: number }> = ({
  episode,
  chunkStart,
  chunkEnd,
}) => {
  const fps = episode.fps || 30;
  const scenes = episode.scenes.slice(chunkStart ?? 0, chunkEnd ?? episode.scenes.length);
  const isFullEpisode = chunkStart === undefined && chunkEnd === undefined && episode.scenes.length >= 2;
  const introFrames = isFullEpisode ? Math.round(fps * 3.0) : 0;
  const outroFrames = isFullEpisode ? Math.round(fps * 3.2) : 0;

  return (
    <AbsoluteFill>
      <Series>
        {introFrames > 0 && (
          <Series.Sequence key="intro-bumper" durationInFrames={introFrames}>
            <ShowBumper kind="intro" title={episode.title} durationFrames={introFrames} />
          </Series.Sequence>
        )}
        {scenes.map((scene, index) => (
          <Series.Sequence
            key={scene.scene_id}
            durationInFrames={getSceneDurationFrames(scene, fps)}
          >
            <Scene scene={scene} showSubtitles={episode.show_subtitles}
              previousScene={episode.scenes[(chunkStart ?? 0) + index - 1]} />
          </Series.Sequence>
        ))}
        {outroFrames > 0 && (
          <Series.Sequence key="outro-bumper" durationInFrames={outroFrames}>
            <ShowBumper kind="outro" title={episode.title} durationFrames={outroFrames} />
          </Series.Sequence>
        )}
      </Series>
      {episode.bg_music_file && <Audio src={staticFile(episode.bg_music_file)} volume={0.12} loop />}
    </AbsoluteFill>
  );
};

export const RemotionRoot: React.FC = () => {
  return (
    <>
      <Composition
        id="EpisodeComposition"
        component={EpisodeComposition}
        defaultProps={{ episode: DEFAULT_EPISODE }}
        calculateMetadata={({ props }) => {
          const ep = props.episode || DEFAULT_EPISODE;
          const fps = ep.fps || (ep.render_mode === "preview" ? 15 : 30);
          const width = ep.resolution?.width || (ep.render_mode === "preview" ? 1280 : 1920);
          const height = ep.resolution?.height || (ep.render_mode === "preview" ? 720 : 1080);
          const scenes = ep.scenes.slice(props.chunkStart ?? 0, props.chunkEnd ?? ep.scenes.length);
          const isFullEpisode = props.chunkStart === undefined && props.chunkEnd === undefined && ep.scenes.length >= 2;
          const bumperFrames = isFullEpisode ? Math.round(fps * 3.0) + Math.round(fps * 3.2) : 0;
          const durationInFrames = Math.max(
            fps,
            bumperFrames + scenes.reduce((acc, s) => acc + getSceneDurationFrames(s, fps), 0)
          );
          return { fps, width, height, durationInFrames };
        }}
      />
    </>
  );
};
