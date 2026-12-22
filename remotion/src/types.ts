export type TimeOfDay = "sunrise" | "day" | "sunset" | "night";
export type WeatherType = "clear" | "windy_light" | "rain" | "snow" | "autumn_leaves";
export type ParticleKind = "fireflies" | "drifting_dust" | "rain" | "snow" | "leaves";
export type BackgroundKind = "bedroom_window" | "meadow_hill" | "cozy_living_room" | "garden_path";

export type CharacterAction =
  | "idle"
  | "walk"
  | "wave"
  | "talk"
  | "jump"
  | "celebrate"
  | "sleep"
  | "yawn"
  | "point"
  | "reach"
  | "breathe"
  | "inspect"
  | "sit";

export type CharacterEmotion =
  | "happy"
  | "calm"
  | "curious"
  | "excited"
  | "surprised"
  | "sleepy"
  | "sad";

export type LipSyncState = "closed" | "narrow" | "half" | "open" | "wide";

export interface NumericRange {
  from: number;
  to: number;
}

export interface TimeOfDayRange {
  from: TimeOfDay;
  to: TimeOfDay;
}

export interface SceneCamera {
  zoom_from: number;
  zoom_to: number;
  focus_x: number;
  focus_y?: number;
}

export interface SceneEnvironment {
  time_of_day: TimeOfDayRange;
  weather: WeatherType;
  wind_strength: number; // 0.0 - 1.0
  sun_angle: NumericRange; // degrees, e.g. 15 -> -15 (below 0 = night/moon)
  indoor_lamp: NumericRange; // 0.0 -> 1.0
  ambient_particles: ParticleKind[];
}

export interface DialogueItem {
  speaker: "numi" | "mom" | "dad" | "friend" | "narrator";
  voice: string;
  text: string;
  emotion: CharacterEmotion;
  action: CharacterAction;
  from_x: number; // 0.15 - 0.85
  to_x: number;
  sfx?: string;
  audio_file?: string; // relative path inside public/ or staticFile()
  duration_ms: number;
  start_ms?: number;
  lip_sync?: LipSyncState[];
}

export interface EpisodeScene {
  scene_id: string;
  background: BackgroundKind;
  camera: SceneCamera;
  environment: SceneEnvironment;
  dialogues: DialogueItem[];
  duration_ms?: number;
  story_object?: StoryObject;
}

export interface StoryObject {
  kind: "none" | "blocks" | "ball" | "book" | "plant" | "cup" | "puzzle";
  motion: "still" | "place" | "fall" | "build" | "roll" | "open" | "close" | "water";
  state_from: "resting" | "stacked" | "scattered" | "closed" | "open";
  state_to: "resting" | "stacked" | "scattered" | "closed" | "open";
  x: number;
  start: number;
  end: number;
  sfx_file?: string;
}

export interface EpisodeSpec {
  episode_id: string;
  title: string;
  render_mode: "preview" | "production";
  fps: number;
  resolution: { width: number; height: number };
  show_subtitles?: boolean;
  bg_music_file?: string;
  scenes: EpisodeScene[];
}
