from __future__ import annotations

import dataclasses
import json
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

VALID_NARRATIVE_ROLES = ("intro", "highlight", "comment", "outro")
VALID_SHOT_SCALES = ("远景", "中景", "特写")
VALID_TRANSITIONS = ("cut", "none", "fade", "fadeblack", "slide")
VALID_PIP_POSITIONS = ("top-right", "bottom-right", "top-left", "bottom-left", "center", "custom")
VALID_COLOR_PRESETS = ("none", "cinematic_teal", "film_warm", "docu_clean", "vintage_fade", "vivid_pop")
VALID_CAMERA_MOTIONS = ("none", "zoom_in_slow", "zoom_out_slow", "pan_left", "pan_right")
VALID_SUBTITLE_STYLES = ("clean_outline", "cinema_thin", "dark_pill", "warm_film")
VALID_SUBTITLE_SIZES = ("small", "medium", "large")
VALID_SUBTITLE_POSITIONS = ("bottom", "raised")
VALID_SUBTITLE_ITEM_POSITIONS = ("bottom", "top", "center", "custom")

DEFAULT_SUBTITLE_STYLE: dict[str, Any] = {
    "preset": "clean_outline",
    "font_size": "medium",
    "position": "bottom",
    "visible": True,
}

SUPPORTED_EDIT_ACTIONS = {
    "trim_clip",
    "split_clip",
    "set_speed",
    "remove_clip",
    "add_clip",
    "reorder_clips",
    "update_subtitle",
    "clear_subtitles",
    "update_fact",
    "replace_clip_asset",
    "toggle_lock",
    "set_transition",
    "add_pip",
    "update_pip",
    "remove_pip",
    "update_project_settings",
    "apply_style_preset",
    "set_camera_motion",
    "add_subtitle_item",
    "update_subtitle_item",
    "remove_subtitle_item",
}


def _filter_fields(cls_type: Any, raw: dict[str, Any]) -> dict[str, Any]:
    allowed = {f.name for f in dataclasses.fields(cls_type)}
    return {k: v for k, v in raw.items() if k in allowed}


@dataclass
class ShotPlanItem:
    """[B02 / P1] 拍前 AI 拍摄策划单项。"""

    plan_id: str
    shot_scale: str  # 远景 / 中景 / 特写
    description: str
    suggested_sec: float = 3.5
    completed: bool = False


@dataclass
class KeyframeInfo:
    """视频代表帧信息及视觉语义标注。"""

    timestamp_sec: float
    image_path: str
    sharpness_score: float = 0.0
    brightness_score: float = 0.0
    stability_score: float = 100.0
    exposure_score: float = 100.0
    size_bytes: int = 0
    scene_summary: str = ""
    visual_tags: list[str] = field(default_factory=list)
    shot_scale: str = "中景"


@dataclass
class SubShot:
    """[B04] HSV 场景切分 + 长视频高光分段产生的独立子镜头。"""

    subshot_id: str
    asset_id: str
    start_sec: float
    end_sec: float
    quality_score: float = 0.0
    sharpness_score: float = 0.0
    stability_score: float = 100.0
    exposure_score: float = 100.0
    motion_energy: float = 0.0  # 画面动作幅度（用于高潮快切选片）
    is_shaky_or_blurry: bool = False
    best_timestamp_sec: float = 0.0
    keyframe_path: str = ""
    scene_summary: str = ""


@dataclass
class MediaAsset:
    """单条实拍视频素材的元数据、三层理解索引（L1/L2/L3）、子镜头与三维画质特征。"""

    asset_id: str
    file_path: str
    filename: str
    duration_sec: float
    width: int
    height: int
    fps: float
    file_size_bytes: int
    has_audio: bool = False
    analyzed: bool = False
    excluded: bool = False
    index_level: str = "L1"  # L1 基础信息 / L2 内容索引 / L3 深度视觉精读
    quality_score: float = 0.0
    sharpness_score: float = 0.0
    stability_score: float = 100.0
    exposure_score: float = 100.0
    is_shaky_or_blurry: bool = False
    low_quality_reason: str = ""
    shot_scale: str = "中景"
    scene_summary: str = ""
    visual_tags: list[str] = field(default_factory=list)
    location_hint: str = ""
    transcript_text: str = ""  # 原声 ASR 文本缓存（支持音视频跨模态检索）
    deep_visual_notes: str = ""  # L3 按需深度视觉理解缓存
    capture_order: int = 0
    keyframes: list[KeyframeInfo] = field(default_factory=list)
    subshots: list[SubShot] = field(default_factory=list)


@dataclass
class NarrativeSegment:
    """[B08] 口述语义解析后的结构化叙事段落。"""

    seg_id: str
    raw_text: str
    clean_text: str
    role: str = "highlight"  # intro / highlight / comment / outro
    sentiment: str = "positive"  # positive / neutral / critical
    keywords: list[str] = field(default_factory=list)
    entities: list[str] = field(default_factory=list)
    preferred_scale: str = "中景"
    estimated_sec: float = 3.5
    source_asset_id: str = ""


@dataclass
class FactCheckItem:
    """客观事实核对卡（价格、店名、地点、菜品），防 AI 幻觉。"""

    fact_id: str
    category: str  # place / price / dish / time / other
    label: str
    extracted_value: str
    source_seg_id: str = ""
    confirmed: bool = False
    user_override: str = ""

    @property
    def final_value(self) -> str:
        return self.user_override.strip() if self.user_override.strip() else self.extracted_value


@dataclass
class TimelineClip:
    """视频主轨时间线最小执行单元（含接缝转场、绑定字幕与锁定约束）。"""

    clip_id: str
    asset_id: str
    in_sec: float
    out_sec: float
    speed: float = 1.0
    volume: float = 1.0
    subtitle_text: str = ""
    seg_id: str = ""
    narrative_role: str = "highlight"  # intro / build / climax / outro / highlight
    shot_scale: str = "中景"
    transition: str = "cut"  # cut / none / fade / fadeblack / slide
    transition_duration: float = 0.45
    camera_motion: str = "none"  # none / zoom_in_slow / zoom_out_slow / pan_left / pan_right
    color_preset: str = ""  # 可选单镜调色覆盖；留空则继承工程全局 color_preset
    beat_aligned: bool = False  # 是否已由音频节拍适配器对齐鼓点
    title_overlay: str = ""  # 仅片头镜头可带极简电影感片名
    match_score: float = 0.0
    reason: str = ""
    locked: bool = False

    @property
    def effective_duration(self) -> float:
        raw = max(0.1, self.out_sec - self.in_sec)
        return round(raw / max(0.25, self.speed), 2)


@dataclass
class PipClip:
    """画中画轨（PiP）独立叠加单元（支持多子轨自动分层、自由坐标 (x, y)、层级 z_index 与主轨锚点依赖）。"""

    pip_id: str
    asset_id: str
    timeline_start_sec: float
    in_sec: float
    out_sec: float
    speed: float = 1.0
    position: str = "top-right"  # top-right / bottom-right / top-left / bottom-left / center / custom
    scale: float = 0.34  # 占主画面宽度比例 [0.18, 0.65]
    opacity: float = 1.0
    volume: float = 0.0  # 默认静音避免与主轨人声打架
    anchor_clip_id: str = ""  # 可选绑定的主轨镜头依赖锚点
    label: str = ""
    locked: bool = False
    track_index: int = 0  # 动态子轨道号（0, 1, 2...，同屏重叠时自动分配新轨）
    x: float | None = None  # 归一化自由横坐标 [0.0, 0.92]（非空时优先于 position）
    y: float | None = None  # 归一化自由纵坐标 [0.0, 0.92]（非空时优先于 position）
    z_index: int = 1  # 同屏叠放层级（数值越大越靠上）

    @property
    def effective_duration(self) -> float:
        raw = max(0.1, self.out_sec - self.in_sec)
        return round(raw / max(0.25, self.speed), 2)

    @property
    def timeline_end_sec(self) -> float:
        return round(self.timeline_start_sec + self.effective_duration, 2)


@dataclass
class SubtitleItem:
    """独立可叠加字幕轨单元（支持跨镜头显示、多子轨同时叠加与自由坐标 (x, y)）。"""

    sub_id: str
    text: str
    start_sec: float
    end_sec: float
    track_index: int = 0  # 动态字幕子轨道号（0, 1, 2...，同屏重叠自动分轨）
    position: str = "bottom"  # bottom / top / center / custom
    x: float | None = None  # 归一化中心横坐标 [0.1, 0.9]
    y: float | None = None  # 归一化中心纵坐标 [0.06, 0.94]
    style_preset: str = ""  # 留空继承工程全局 subtitle_style.preset
    font_size: str = ""  # 留空继承工程全局 subtitle_style.font_size
    anchor_clip_id: str = ""
    locked: bool = False


@dataclass
class UIStateSnapshot:
    """[机制 A · 第 8 维感知] 前端剪辑工作台当前操作状态实时快照。"""

    playhead_sec: float = 0.0
    selected_type: str = ""  # clip / pip / asset / subtitle / ""
    selected_id: str = ""
    active_track: str = "main"  # main / pip / subtitle / audio
    active_tool: str = "select"
    recent_manual_ops: list[str] = field(default_factory=list)


@dataclass
class EditAction:
    """受约束结构化操作指令（支持风险分级、级联影响说明与局部采纳）。"""

    action_id: str
    action_type: str
    description: str
    params: dict[str, Any] = field(default_factory=dict)
    enabled: bool = True
    risk_level: str = "low"  # low / medium / high
    cascade_effects: list[str] = field(default_factory=list)

    @classmethod
    def create(
        cls,
        action_type: str,
        description: str,
        params: dict[str, Any],
        risk_level: str = "low",
        cascade_effects: list[str] | None = None,
    ) -> "EditAction":
        return cls(
            action_id=f"act_{uuid.uuid4().hex[:8]}",
            action_type=action_type,
            description=description,
            params=params,
            enabled=True,
            risk_level=risk_level,
            cascade_effects=list(cascade_effects or []),
        )


@dataclass
class EDLProject:
    """
    统一剪辑工程状态模型（Single Source of Truth）：
    聚合素材状态、时间线状态（主轨+画中画+转场）、编辑状态、播放操作状态、项目设置与不可变版本历史，
    内置 state_revision 乐观锁版本号保障工作台与 AI Copilot 实时强一致。
    """

    project_id: str
    title: str
    theme: str = "美食探店"
    target_duration_sec: float = 15.0
    aspect_ratio: str = "9:16"
    version: int = 1
    state_revision: int = 1  # 单调递增乐观锁版本号（任何手动/AI/回滚变更均 +1）
    ai_perception_state: str = "synced"  # synced（实时同步） / indexing（后台分析） / reasoning（深度推理）
    status: str = "draft"  # draft / analyzed / rough_cut / ready / exported
    intent: str = ""
    director_prompt: str = ""  # 导演剪辑要求（绝不直接当字幕贴出）
    subtitle_mode: str = "none"  # none / poetic / narration
    keep_original_audio: bool = True
    bgm_ducking: bool = True
    bgm_volume: float = 0.35
    color_preset: str = "none"  # 全局画面风格预设（适配 lemo-opuscar）
    j_cut_sec: float = 0.0  # 声画错位 J-Cut 提前切入时长 [0.0, 0.8]
    beat_times_sec: list[float] = field(default_factory=list)  # 缓存的 BGM 鼓点时间戳（适配 pdoom-video）
    subtitle_style: dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_SUBTITLE_STYLE))
    ai_disclosure_text: str = "AI 辅助粗剪 · 实拍原素材"
    shot_plan: list[ShotPlanItem] = field(default_factory=list)
    assets: list[MediaAsset] = field(default_factory=list)
    narrative_segments: list[NarrativeSegment] = field(default_factory=list)
    fact_checks: list[FactCheckItem] = field(default_factory=list)
    timeline: list[TimelineClip] = field(default_factory=list)
    pip_clips: list[PipClip] = field(default_factory=list)
    subtitles: list[SubtitleItem] = field(default_factory=list)
    ui_state: UIStateSnapshot = field(default_factory=UIStateSnapshot)
    edit_history: list[dict[str, Any]] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)

    @property
    def total_duration_sec(self) -> float:
        return round(sum(c.effective_duration for c in self.timeline), 2)

    def bump_revision(self, manual_op_note: str = "") -> int:
        self.state_revision = int(self.state_revision) + 1
        if manual_op_note:
            ops = list(self.ui_state.recent_manual_ops)
            ops.append(manual_op_note)
            self.ui_state.recent_manual_ops = ops[-8:]
        return self.state_revision

    def get_asset(self, asset_id: str) -> MediaAsset | None:
        for a in self.assets:
            if a.asset_id == asset_id:
                return a
        return None

    def get_clip(self, clip_id: str) -> TimelineClip | None:
        for c in self.timeline:
            if c.clip_id == clip_id:
                return c
        return None

    def get_pip(self, pip_id: str) -> PipClip | None:
        for p in self.pip_clips:
            if p.pip_id == pip_id:
                return p
        return None

    def get_subtitle(self, sub_id: str) -> SubtitleItem | None:
        for s in self.subtitles:
            if s.sub_id == sub_id:
                return s
        return None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["total_duration_sec"] = self.total_duration_sec
        for f_obj, f_dict in zip(self.fact_checks, data["fact_checks"]):
            f_dict["final_value"] = f_obj.final_value
        t_cursor = 0.0
        for c_obj, c_dict in zip(self.timeline, data["timeline"]):
            dur = c_obj.effective_duration
            c_dict["effective_duration"] = dur
            c_dict["timeline_start_sec"] = round(t_cursor, 2)
            c_dict["timeline_end_sec"] = round(t_cursor + dur, 2)
            t_cursor += dur
        for p_obj, p_dict in zip(self.pip_clips, data["pip_clips"]):
            p_dict["effective_duration"] = p_obj.effective_duration
            p_dict["timeline_end_sec"] = p_obj.timeline_end_sec
        return data

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)

    def save(self, path: str | Path) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(self.to_json(), encoding="utf-8")
        return p

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "EDLProject":
        assets = []
        for a in data.get("assets", []):
            kfs = [KeyframeInfo(**_filter_fields(KeyframeInfo, k)) for k in a.get("keyframes", [])]
            subs = [SubShot(**_filter_fields(SubShot, s)) for s in a.get("subshots", [])]
            a_copy = _filter_fields(MediaAsset, {k: v for k, v in a.items() if k not in ("keyframes", "subshots")})
            if a_copy.get("analyzed") and a_copy.get("index_level", "L1") == "L1":
                a_copy["index_level"] = "L2"
            assets.append(MediaAsset(**a_copy, keyframes=kfs, subshots=subs))

        f_list = [FactCheckItem(**_filter_fields(FactCheckItem, f)) for f in data.get("fact_checks", [])]
        t_list = [TimelineClip(**_filter_fields(TimelineClip, t)) for t in data.get("timeline", [])]
        p_list = [PipClip(**_filter_fields(PipClip, p)) for p in data.get("pip_clips", [])]
        s_list = [SubtitleItem(**_filter_fields(SubtitleItem, s)) for s in data.get("subtitles", [])]
        ui_raw = data.get("ui_state") or {}
        ui_obj = UIStateSnapshot(**_filter_fields(UIStateSnapshot, ui_raw)) if isinstance(ui_raw, dict) else UIStateSnapshot()

        return cls(
            project_id=data["project_id"],
            title=data["title"],
            theme=data.get("theme", "美食探店"),
            target_duration_sec=float(data.get("target_duration_sec", 15.0)),
            aspect_ratio=data.get("aspect_ratio", "9:16"),
            version=int(data.get("version", 1)),
            state_revision=int(data.get("state_revision", max(1, int(data.get("version", 1))))),
            ai_perception_state=str(data.get("ai_perception_state", "synced")),
            status=data.get("status", "draft"),
            intent=data.get("intent", ""),
            director_prompt=data.get("director_prompt", ""),
            subtitle_mode=data.get("subtitle_mode", "none"),
            keep_original_audio=bool(data.get("keep_original_audio", True)),
            bgm_ducking=bool(data.get("bgm_ducking", True)),
            bgm_volume=float(data.get("bgm_volume", 0.35)),
            color_preset=str(data.get("color_preset", "none")),
            j_cut_sec=float(data.get("j_cut_sec", 0.0)),
            beat_times_sec=[float(x) for x in data.get("beat_times_sec", []) if isinstance(x, (int, float))],
            subtitle_style={**DEFAULT_SUBTITLE_STYLE, **(data.get("subtitle_style") or {})},
            ai_disclosure_text=data.get("ai_disclosure_text", "AI 辅助粗剪 · 实拍原素材"),
            shot_plan=[ShotPlanItem(**_filter_fields(ShotPlanItem, p)) for p in data.get("shot_plan", [])],
            assets=assets,
            narrative_segments=[NarrativeSegment(**_filter_fields(NarrativeSegment, s)) for s in data.get("narrative_segments", [])],
            fact_checks=f_list,
            timeline=t_list,
            pip_clips=p_list,
            subtitles=s_list,
            ui_state=ui_obj,
            edit_history=list(data.get("edit_history", [])),
            metrics=dict(data.get("metrics", {})),
        )

    @classmethod
    def load(cls, path: str | Path) -> "EDLProject":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))
