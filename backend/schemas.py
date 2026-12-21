from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, Field


def ok_response(data: Any = None, message: str = "ok") -> dict[str, Any]:
    return {"code": 0, "message": message, "data": data}


class CreateProjectReq(BaseModel):
    title: str = Field(..., min_length=1, max_length=80)
    theme: str = "美食探店"
    aspect_ratio: str = "9:16"
    target_duration_sec: float = Field(default=15.0, ge=5.0, le=120.0)
    generate_shot_plan: bool = True


class ShotPlanReq(BaseModel):
    user_hint: str = ""
    title: Optional[str] = None
    theme: Optional[str] = None
    aspect_ratio: Optional[str] = None
    target_duration_sec: Optional[float] = None


class ToggleShotPlanReq(BaseModel):
    completed: bool


class AnalyzeAssetsReq(BaseModel):
    enable_vlm: bool = False
    sample_interval_sec: float = Field(default=0.5, ge=0.25, le=4.0)


class PatchAssetReq(BaseModel):
    filename: Optional[str] = None
    shot_scale: Optional[str] = None
    visual_tags: Optional[list[str]] = None
    scene_summary: Optional[str] = None
    location_hint: Optional[str] = None
    excluded: Optional[bool] = None


class TranscribeReq(BaseModel):
    asset_ids: list[str] = Field(default_factory=list)
    use_uploaded_audio: bool = False


class NarrationItemInput(BaseModel):
    text: str
    source_asset_id: str = ""


class ParseNarrationReq(BaseModel):
    inputs: list[NarrationItemInput]


class GenerateEdlReq(BaseModel):
    target_duration_sec: Optional[float] = None
    aspect_ratio: Optional[str] = None
    mode: str = "single"  # single | multi
    cut_mode: str = "director"  # director | narration_1v1
    director_prompt: Optional[str] = None
    subtitle_mode: str = "none"  # none | poetic | narration


class ConfirmFactReq(BaseModel):
    new_value: str
    confirmed: bool = True


class ParseNlActionReq(BaseModel):
    instruction: str


class EditActionInput(BaseModel):
    action_id: str = ""
    action_type: str
    description: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    risk_level: str = "low"
    cascade_effects: list[str] = Field(default_factory=list)


class ApplyActionsReq(BaseModel):
    actions: list[EditActionInput]
    instruction: str = "手动/对话编辑"
    base_revision: Optional[int] = None


class RollbackReq(BaseModel):
    target_version: int


class RenderReq(BaseModel):
    resolution: str = "720p"  # 720p | 1080p | 2k | source
    aspect_ratio: Optional[str] = None
    keep_audio: bool = True
    use_bgm: bool = True


class AiSettingsReq(BaseModel):
    api_key: str = ""
    base_url: str = "https://api.siliconflow.cn/v1"
    chat_model: str = "Qwen/Qwen2.5-72B-Instruct"
    vlm_model: str = "Qwen/Qwen2.5-VL-72B-Instruct"
    asr_model: str = "FunAudioLLM/SenseVoiceSmall"


# ==================== Stage 1: JianYi AI Copilot 四层内核协议 ====================
class UIStateSyncReq(BaseModel):
    playhead_sec: Optional[float] = None
    selected_type: Optional[str] = None  # clip | pip | asset | subtitle | ""
    selected_id: Optional[str] = None
    active_track: Optional[str] = None  # main | pip | subtitle | audio
    active_tool: Optional[str] = None
    manual_op_note: str = ""


class CopilotChatReq(BaseModel):
    message: str = Field(..., min_length=1, max_length=1000)
    base_revision: Optional[int] = None
    execution_mode: str = "auto"  # auto（单步快执+多步局部采纳） | propose（全部先出方案卡片）
    ui_state: Optional[UIStateSyncReq] = None


class CopilotApplyPartialReq(BaseModel):
    message_id: str
    actions: list[EditActionInput]
    base_revision: Optional[int] = None


class CopilotRegenItemReq(BaseModel):
    message_id: str
    action_index: int = Field(..., ge=0)
    user_hint: str = ""


class ProjectMemoryUpdateReq(BaseModel):
    style_constraints: Optional[list[str]] = None
    pacing_note: Optional[str] = None
    transition_note: Optional[str] = None
    subtitle_note: Optional[str] = None
    promote_to_global_rule: str = ""
    clear_chat_history: bool = False


class UserPreferencesUpdateReq(BaseModel):
    default_aspect_ratio: Optional[str] = None
    default_subtitle_mode: Optional[str] = None
    pacing_habit: Optional[str] = None
    transition_habit: Optional[str] = None
    default_bgm_ducking: Optional[bool] = None
    default_keep_original_audio: Optional[bool] = None
    preferred_execution_mode: Optional[str] = None
    custom_rules: Optional[list[str]] = None
