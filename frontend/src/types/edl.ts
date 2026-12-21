export interface ShotPlanItem {
  plan_id: string;
  shot_scale: "远景" | "中景" | "特写" | string;
  description: string;
  suggested_sec: number;
  completed: boolean;
}

export interface SubShot {
  subshot_id: string;
  asset_id: string;
  start_sec: number;
  end_sec: number;
  quality_score: number;
  sharpness_score: number;
  stability_score: number;
  exposure_score: number;
  motion_energy?: number;
  is_shaky_or_blurry: boolean;
  best_timestamp_sec: number;
  scene_summary?: string;
}

export interface MediaAsset {
  asset_id: string;
  filename: string;
  duration_sec: number;
  width: number;
  height: number;
  fps: number;
  file_size_bytes: number;
  has_audio: boolean;
  analyzed: boolean;
  excluded: boolean;
  index_level?: "L1" | "L2" | "L3" | string;
  quality_score: number;
  sharpness_score: number;
  stability_score: number;
  exposure_score: number;
  is_shaky_or_blurry: boolean;
  low_quality_reason: string;
  shot_scale: string;
  scene_summary: string;
  visual_tags: string[];
  location_hint: string;
  transcript_text?: string;
  deep_visual_notes?: string;
  capture_order: number;
  video_url: string;
  thumb_url: string;
  subshots: SubShot[];
}

export interface NarrativeSegment {
  seg_id: string;
  raw_text: string;
  clean_text: string;
  role: string;
  sentiment: string;
  keywords: string[];
  entities: string[];
  preferred_scale: string;
  estimated_sec: number;
  source_asset_id: string;
}

export interface FactCheckItem {
  fact_id: string;
  category: string;
  label: string;
  extracted_value: string;
  final_value: string;
  source_seg_id: string;
  confirmed: boolean;
  user_override: string;
}

export interface TimelineClip {
  clip_id: string;
  asset_id: string;
  asset_name?: string;
  video_url?: string;
  thumb_url?: string;
  in_sec: number;
  out_sec: number;
  speed: number;
  volume?: number;
  effective_duration: number;
  timeline_start_sec?: number;
  timeline_end_sec?: number;
  subtitle_text: string;
  seg_id: string;
  narrative_role: string;
  shot_scale: string;
  transition?: string; // cut | none | fade | fadeblack | slide
  transition_duration?: number;
  camera_motion?: "none" | "zoom_in_slow" | "zoom_out_slow" | "pan_left" | "pan_right" | string;
  color_preset?: string;
  beat_aligned?: boolean;
  title_overlay?: string;
  match_score: number;
  reason: string;
  locked: boolean;
}

export interface PipClip {
  pip_id: string;
  asset_id: string;
  label?: string;
  video_url?: string;
  thumb_url?: string;
  timeline_start_sec: number;
  timeline_end_sec: number;
  in_sec: number;
  out_sec: number;
  speed: number;
  effective_duration: number;
  position: "top-right" | "bottom-right" | "top-left" | "bottom-left" | "center" | "custom" | string;
  scale: number;
  opacity: number;
  volume: number;
  anchor_clip_id: string;
  locked: boolean;
  track_index?: number;
  x?: number | null;
  y?: number | null;
  z_index?: number;
}

export interface UIStateSnapshot {
  playhead_sec: number;
  selected_type: "clip" | "pip" | "asset" | "subtitle" | "" | string;
  selected_id: string;
  active_track: "main" | "pip" | "subtitle" | "audio" | string;
  active_tool?: string;
  recent_manual_ops?: string[];
}

export interface EditAction {
  action_id: string;
  action_type: string;
  description: string;
  params: Record<string, unknown>;
  enabled: boolean;
  risk_level?: "low" | "medium" | "high" | string;
  cascade_effects?: string[];
}

export interface CopilotMessage {
  message_id: string;
  timestamp: string;
  role: "user" | "assistant" | string;
  content: string;
  intent?: string;
  mode?: "user" | "executed" | "proposal" | "conflict" | "qa" | string;
  actions?: EditAction[];
  applied_summaries?: string[];
  cascade_notes?: string[];
  warnings?: string[];
  version_before?: number | null;
  version_after?: number | null;
  state_revision?: number | null;
  reverted?: boolean;
}

export interface ProjectMemoryData {
  style_constraints: string[];
  pacing_note: string;
  transition_note: string;
  subtitle_note: string;
  rejected_suggestions?: string[];
}

export interface UserPreferencesData {
  default_aspect_ratio: string;
  default_subtitle_mode: string;
  pacing_habit: string;
  transition_habit: string;
  default_bgm_ducking: boolean;
  default_keep_original_audio: boolean;
  preferred_execution_mode: string;
  custom_rules: string[];
}

export interface RenderQaReport {
  passed: boolean;
  video_stream_ok: boolean;
  audio_stream_ok: boolean;
  actual_resolution: string;
  resolution_matched: boolean;
  actual_duration_sec: number;
  black_frame_warnings: string[];
  unconfirmed_facts_count: number;
  unconfirmed_facts: string[];
}

export interface RenderInfo {
  version: number;
  resolution: string;
  width?: number;
  height?: number;
  aspect_ratio: string;
  clip_count: number;
  cache_hits: number;
  rendered_clips: number;
  transitions_applied?: number;
  pip_count_applied?: number;
  color_preset?: string;
  audio_preserved_clips: number;
  bgm_ducking_applied: boolean;
  expected_duration_sec: number;
  actual_duration_sec?: number;
  render_elapsed_sec: number;
  output_size_kb: number;
  video_url: string;
  download_url?: string;
  qa_report?: RenderQaReport;
}

export interface SubtitleItem {
  sub_id: string;
  text: string;
  start_sec: number;
  end_sec: number;
  track_index?: number;
  position?: "bottom" | "top" | "center" | "custom" | string;
  x?: number | null;
  y?: number | null;
  style_preset?: string;
  font_size?: string;
  anchor_clip_id?: string;
  locked?: boolean;
}

export interface SubtitleStyle {
  preset: "clean_outline" | "cinema_thin" | "dark_pill" | "warm_film" | string;
  font_size: "small" | "medium" | "large" | string;
  position: "bottom" | "raised" | string;
  visible: boolean;
}

export interface EDLProject {
  project_id: string;
  title: string;
  theme: string;
  target_duration_sec: number;
  total_duration_sec: number;
  aspect_ratio: string;
  version: number;
  state_revision: number;
  ai_perception_state: "synced" | "indexing" | "reasoning" | string;
  status: string;
  intent: string;
  director_prompt?: string;
  subtitle_mode?: string;
  keep_original_audio?: boolean;
  bgm_ducking?: boolean;
  bgm_volume?: number;
  color_preset?: string;
  j_cut_sec?: number;
  beat_times_sec?: number[];
  subtitle_style?: SubtitleStyle;
  ai_disclosure_text: string;
  shot_plan: ShotPlanItem[];
  assets: MediaAsset[];
  narrative_segments: NarrativeSegment[];
  fact_checks: FactCheckItem[];
  timeline: TimelineClip[];
  pip_clips: PipClip[];
  subtitles?: SubtitleItem[];
  ui_state?: UIStateSnapshot;
  edit_history: Array<{
    version: number;
    parent_version?: number;
    state_revision?: number;
    instruction: string;
    applied_actions: string[];
    cascade_notes?: string[];
  }>;
  narration_inputs?: Array<{ text: string; source_asset_id: string }>;
  renders?: Record<string, RenderInfo>;
  latest_render_url?: string;
  bgm_url?: string;
  updated_at?: string;
}

export interface ProjectSummary {
  project_id: string;
  title: string;
  theme: string;
  status: string;
  aspect_ratio: string;
  target_duration_sec: number;
  total_duration_sec: number;
  version: number;
  state_revision?: number;
  ai_perception_state?: string;
  assets_count: number;
  clips_count: number;
  pip_count?: number;
  updated_at: string;
  cover_url: string;
  latest_render_url: string;
}
