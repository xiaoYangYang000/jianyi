import type {
  CopilotMessage,
  EDLProject,
  EditAction,
  FactCheckItem,
  MediaAsset,
  NarrativeSegment,
  ProjectMemoryData,
  ProjectSummary,
  RenderInfo,
  ShotPlanItem,
  UIStateSnapshot,
  UserPreferencesData,
} from "../types/edl";

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  const body = await res.json().catch(() => ({}));
  if (!res.ok || (typeof body.code === "number" && body.code !== 0)) {
    throw new Error(body.detail || body.message || `请求失败 (HTTP ${res.status})`);
  }
  return body.data as T;
}

export const api = {
  listProjects: () => request<ProjectSummary[]>("/api/v1/projects"),

  createProject: (payload: {
    title: string;
    theme: string;
    aspect_ratio: string;
    target_duration_sec: number;
    generate_shot_plan?: boolean;
  }) =>
    request<EDLProject>("/api/v1/projects", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  getProject: (pid: string) => request<EDLProject>(`/api/v1/projects/${pid}`),

  deleteProject: (pid: string) =>
    request<{ deleted: boolean; freed_kb: number }>(`/api/v1/projects/${pid}`, {
      method: "DELETE",
    }),

  generateShotPlan: (
    pid: string,
    payload: {
      user_hint?: string;
      title?: string;
      theme?: string;
      aspect_ratio?: string;
      target_duration_sec?: number;
    } = {}
  ) =>
    request<{ shot_plan: ShotPlanItem[]; used_llm: boolean; project: EDLProject }>(`/api/v1/projects/${pid}/shot-plan`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  toggleShotPlan: (pid: string, planId: string, completed: boolean) =>
    request<{ shot_plan: ShotPlanItem[] }>(`/api/v1/projects/${pid}/shot-plan/${planId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ completed }),
    }),

  getShotGaps: (pid: string) =>
    request<{ suggestions: string[]; covered_scales: string[] }>(`/api/v1/projects/${pid}/shot-gaps`),

  uploadFiles: (pid: string, files: File[], kind: "video" | "audio" | "bgm" = "video", autoIndex = true) => {
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f));
    fd.append("kind", kind);
    fd.append("auto_index", String(autoIndex));
    return request<{
      uploaded?: MediaAsset[];
      failed?: Array<{ filename: string; reason: string }>;
      media_url?: string;
      filename?: string;
      state_revision?: number;
      ai_perception_state?: string;
    }>(`/api/v1/projects/${pid}/assets/upload`, {
      method: "POST",
      body: fd,
    });
  },

  analyzeAssets: (pid: string, enable_vlm: boolean) =>
    request<{
      assets: MediaAsset[];
      bandwidth_stats: Record<string, number>;
      elapsed_sec: number;
    }>(`/api/v1/projects/${pid}/assets/analyze`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enable_vlm, sample_interval_sec: 0.5 }),
    }),

  patchAsset: (pid: string, aid: string, patch: Partial<MediaAsset>) =>
    request<MediaAsset>(`/api/v1/projects/${pid}/assets/${aid}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    }),

  transcribeNarration: (pid: string, use_uploaded_audio = false) =>
    request<{
      transcripts: Array<{ source_asset_id: string; ok: boolean; text: string; message: string }>;
    }>(`/api/v1/projects/${pid}/narration/transcribe`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ asset_ids: [], use_uploaded_audio }),
    }),

  parseNarration: (pid: string, inputs: Array<{ text: string; source_asset_id: string }>) =>
    request<{
      segments: NarrativeSegment[];
      fact_checks: FactCheckItem[];
      intent: string;
    }>(`/api/v1/projects/${pid}/narration/parse`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ inputs }),
    }),

  generateEdl: (
    pid: string,
    opts: {
      mode?: "single" | "multi";
      cut_mode?: "director" | "narration_1v1";
      director_prompt?: string;
      subtitle_mode?: "none" | "poetic" | "narration";
    } = {}
  ) =>
    request<{ edl: EDLProject; alternatives: EDLProject[] }>(`/api/v1/projects/${pid}/edl/generate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        mode: opts.mode || "single",
        cut_mode: opts.cut_mode || "director",
        director_prompt: opts.director_prompt,
        subtitle_mode: opts.subtitle_mode || "none",
      }),
    }),

  confirmFact: (pid: string, fid: string, new_value: string) =>
    request<{ edl: EDLProject }>(`/api/v1/projects/${pid}/facts/${fid}/confirm`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ new_value, confirmed: true }),
    }),

  parseNlActions: (pid: string, instruction: string) =>
    request<{ proposed_actions: EditAction[] }>(`/api/v1/projects/${pid}/edl/actions/parse`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ instruction }),
    }),

  applyActions: (pid: string, actions: EditAction[], instruction = "编辑微调", base_revision?: number) =>
    request<{ edl: EDLProject; applied: string[]; warnings: string[]; versions: number[] }>(
      `/api/v1/projects/${pid}/edl/actions/apply`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ actions, instruction, base_revision }),
      }
    ),

  getVersions: (pid: string) =>
    request<{
      versions: number[];
      current_version: number;
      history: EDLProject["edit_history"];
      diff: Record<string, unknown> | null;
    }>(`/api/v1/projects/${pid}/edl/versions`),

  rollbackVersion: (pid: string, target_version: number) =>
    request<{ edl: EDLProject; versions: number[] }>(`/api/v1/projects/${pid}/edl/rollback`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ target_version }),
    }),

  renderVideo: (pid: string, opts: { resolution: string; aspect_ratio?: string; keep_audio: boolean; use_bgm: boolean }) =>
    request<RenderInfo>(`/api/v1/projects/${pid}/render`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(opts),
    }),

  getMetrics: (pid: string) =>
    request<{
      bandwidth_stats: Record<string, number>;
      stage_latencies_sec: Record<string, number>;
      render_runs: number;
      clip_cache_hit_rate_percent: number;
      render_history: RenderInfo[];
      token_usage?: {
        api_calls: number;
        prompt_tokens: number;
        completion_tokens: number;
        total_tokens: number;
        estimated_cost_cny: number;
        recent_calls: Array<{
          timestamp: string;
          stage: string;
          kind: string;
          model: string;
          total_tokens: number;
        }>;
      };
    }>(`/api/v1/projects/${pid}/metrics`),

  getAiSettings: () =>
    request<{
      has_api_key: boolean;
      is_chat_ready?: boolean;
      is_vlm_ready?: boolean;
      is_asr_ready?: boolean;
      masked_api_key: string;
      base_url: string;
      chat_model: string;
      vlm_model: string;
      asr_model: string;
      presets: Record<string, Record<string, string>>;
    }>("/api/v1/settings/ai"),

  saveAiSettings: (cfg: Record<string, string>) =>
    request<{ saved: boolean }>("/api/v1/settings/ai", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(cfg),
    }),

  testAiSettings: (cfg: Record<string, string>) =>
    request<{ ok: boolean; message: string }>("/api/v1/settings/ai/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(cfg),
    }),

  // ==================== Stage 1 & 2: JianYi AI Copilot 四层内核接口 ====================
  syncUiState: (
    pid: string,
    payload: Partial<UIStateSnapshot> & { manual_op_note?: string }
  ) =>
    request<{ state_revision: number; ai_perception_state: string; ui_state: UIStateSnapshot }>(
      `/api/v1/projects/${pid}/ui-state`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }
    ),

  getCopilotHistory: (pid: string) =>
    request<{
      state_revision: number;
      ai_perception_state: string;
      messages: CopilotMessage[];
      project_memory: ProjectMemoryData;
    }>(`/api/v1/projects/${pid}/copilot/history`),

  copilotChat: (
    pid: string,
    payload: {
      message: string;
      base_revision?: number;
      execution_mode?: "auto" | "propose";
      ui_state?: Partial<UIStateSnapshot> & { manual_op_note?: string };
    }
  ) =>
    request<{ message: CopilotMessage; edl: EDLProject; state_revision: number }>(
      `/api/v1/projects/${pid}/copilot/chat`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }
    ),

  applyPartialProposal: (
    pid: string,
    payload: { message_id: string; actions: EditAction[]; base_revision?: number }
  ) =>
    request<{
      message: CopilotMessage;
      edl: EDLProject;
      applied: string[];
      cascade_notes: string[];
      warnings: string[];
      state_revision: number;
    }>(`/api/v1/projects/${pid}/copilot/apply-partial`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  regenerateProposalItem: (
    pid: string,
    payload: { message_id: string; action_index: number; user_hint?: string }
  ) =>
    request<{ message: CopilotMessage; regenerated_action: EditAction }>(
      `/api/v1/projects/${pid}/copilot/regenerate-item`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }
    ),

  revertCopilotMessage: (pid: string, messageId: string) =>
    request<{
      message: CopilotMessage;
      edl: EDLProject;
      restored_version: number;
      state_revision: number;
    }>(`/api/v1/projects/${pid}/copilot/revert/${messageId}`, {
      method: "POST",
    }),

  getProjectMemory: (pid: string) => request<ProjectMemoryData>(`/api/v1/projects/${pid}/memory`),

  updateProjectMemory: (
    pid: string,
    payload: Partial<ProjectMemoryData> & { promote_to_global_rule?: string; clear_chat_history?: boolean }
  ) =>
    request<ProjectMemoryData>(`/api/v1/projects/${pid}/memory`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  getUserPreferences: () => request<UserPreferencesData>("/api/v1/preferences"),

  updateUserPreferences: (payload: Partial<UserPreferencesData>) =>
    request<UserPreferencesData>("/api/v1/preferences", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  // ==================== 第三方开源能力适配层接口 ====================
  listAdapters: (category?: string) =>
    request<{
      adapters: Array<{
        adapter_id: string;
        name: string;
        category: string;
        source_project: string;
        healthy: boolean;
        health_detail: string;
        supported_presets: string[];
      }>;
      total: number;
    }>(category ? `/api/v1/adapters?category=${encodeURIComponent(category)}` : "/api/v1/adapters"),

  invokeAdapter: (
    pid: string,
    adapterId: string,
    payload: {
      user_intent?: string;
      params?: Record<string, unknown>;
      auto_apply?: boolean;
      base_revision?: number;
    }
  ) =>
    request<{
      adapter_output: {
        ok: boolean;
        adapter_id: string;
        summary: string;
        proposed_actions: EditAction[];
        artifacts: Array<{ artifact_type: string; file_path: string; duration_sec: number; meta: Record<string, unknown> }>;
        diagnostics: Record<string, unknown>;
        warnings: string[];
        elapsed_sec: number;
        fallback_used: boolean;
      };
      applied: string[];
      warnings: string[];
      edl: EDLProject;
    }>(`/api/v1/projects/${pid}/adapters/${encodeURIComponent(adapterId)}/invoke`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
};
