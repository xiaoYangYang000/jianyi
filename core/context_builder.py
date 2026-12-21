from __future__ import annotations

from typing import Any

from core.memory_manager import ProjectMemory, UserPreferences
from core.models import EDLProject


def build_10d_project_context(
    project: EDLProject,
    multimodal_index: dict[str, Any],
    project_memory: ProjectMemory,
    user_prefs: UserPreferences,
    extra_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    [感知层核心] 将当前工程状态实时编译为紧凑、结构化的 10 维全工程上下文快照（ProjectContextSnapshot），
    确保 AI Copilot 所见状态与前端剪映式工作台 100% 同步一致。
    """
    meta = extra_meta or {}

    # 计算主轨精确时间区间与转场接缝
    t_cursor = 0.0
    main_track_view: list[dict[str, Any]] = []
    subtitles_view: list[dict[str, Any]] = []
    effects_view: list[dict[str, Any]] = []

    for idx, c in enumerate(project.timeline):
        dur = c.effective_duration
        t_start = round(t_cursor, 2)
        t_end = round(t_cursor + dur, 2)
        asset = project.get_asset(c.asset_id)
        main_track_view.append(
            {
                "order": idx + 1,
                "clip_id": c.clip_id,
                "asset_id": c.asset_id,
                "asset_name": asset.filename if asset else c.asset_id,
                "source_in_out": [c.in_sec, c.out_sec],
                "timeline_start_end": [t_start, t_end],
                "duration_sec": dur,
                "narrative_role": c.narrative_role,
                "camera_motion": c.camera_motion,
                "beat_aligned": c.beat_aligned,
                "locked": c.locked,
            }
        )
        if c.subtitle_text:
            subtitles_view.append(
                {
                    "bound_clip_id": c.clip_id,
                    "timeline_start_end": [t_start, t_end],
                    "text": c.subtitle_text,
                }
            )
        effects_view.append(
            {
                "clip_id": c.clip_id,
                "speed": c.speed,
                "volume": c.volume,
                "camera_motion": c.camera_motion,
                "color_preset": c.color_preset or project.color_preset,
                "transition_after": c.transition if idx < len(project.timeline) - 1 else "none",
                "transition_duration": c.transition_duration if idx < len(project.timeline) - 1 else 0.0,
            }
        )
        t_cursor += dur

    pip_track_view = [
        {
            "pip_id": p.pip_id,
            "asset_id": p.asset_id,
            "label": p.label or (project.get_asset(p.asset_id).filename if project.get_asset(p.asset_id) else p.asset_id),
            "timeline_start_end": [p.timeline_start_sec, p.timeline_end_sec],
            "source_in_out": [p.in_sec, p.out_sec],
            "position": p.position,
            "x": p.x,
            "y": p.y,
            "track_index": p.track_index,
            "z_index": p.z_index,
            "scale": p.scale,
            "anchor_clip_id": p.anchor_clip_id,
            "locked": p.locked,
        }
        for p in project.pip_clips
    ]

    # 最近 6 条对话摘要用于多轮指代消解
    recent_dialogue = [
        {
            "role": m.get("role"),
            "content": str(m.get("content", ""))[:180],
            "reverted": bool(m.get("reverted", False)),
        }
        for m in project_memory.chat_messages[-6:]
    ]

    return {
        # 1. 素材库感知（L1 基础元数据）
        "01_assets_library": [
            {
                "asset_id": a.asset_id,
                "name": a.filename,
                "duration_sec": a.duration_sec,
                "resolution": f"{a.width}x{a.height}",
                "fps": a.fps,
                "has_audio": a.has_audio,
                "excluded": a.excluded,
                "index_level": a.index_level,
            }
            for a in project.assets
        ],
        # 2. 视频内容理解（L2/L3 渐进索引）
        "02_visual_content_index": [
            {
                "asset_id": e["asset_id"],
                "name": e["name"],
                "shot_scale": e["l2_content"]["shot_scale"],
                "quality_score": e["l2_content"]["quality_score"],
                "is_shaky_or_blurry": e["l2_content"]["is_shaky_or_blurry"],
                "low_quality_reason": e["l2_content"]["low_quality_reason"],
                "tags": e["l2_content"]["visual_tags"][:6],
                "summary": e["l2_content"]["scene_summary"],
                "deep_notes": e["l3_deep"]["deep_visual_notes"],
                "subshot_count": len(e["l2_content"]["subshots"]),
                "is_used_on_main": e["timeline_bindings"]["is_used_on_main"],
            }
            for e in multimodal_index.get("entries", [])
            if not e.get("excluded")
        ],
        # 3. 时间线感知（多轨结构与排列）
        "03_timeline_structure": {
            "total_duration_sec": project.total_duration_sec,
            "main_video_track": main_track_view,
            "pip_overlay_track": pip_track_view,
            "unused_active_assets": multimodal_index.get("summary", {}).get("unused_active_assets", []),
        },
        # 4. 音视频语义感知
        "04_audio_semantics": {
            "keep_original_audio": project.keep_original_audio,
            "has_bgm": bool(meta.get("bgm_path")),
            "bgm_ducking": project.bgm_ducking,
            "bgm_volume": project.bgm_volume,
            "j_cut_sec": project.j_cut_sec,
            "beat_count": len(project.beat_times_sec),
            "asset_transcripts": {
                a.asset_id: a.transcript_text for a in project.assets if a.transcript_text
            },
        },
        # 5. 字幕与事实文本感知
        "05_subtitles_and_facts": {
            "subtitle_mode": project.subtitle_mode,
            "subtitle_style": project.subtitle_style,
            "opening_title": project.timeline[0].title_overlay if project.timeline else "",
            "subtitles": subtitles_view,
            "independent_subtitles": [
                {
                    "sub_id": s.sub_id,
                    "track_index": s.track_index,
                    "start_end": [s.start_sec, s.end_sec],
                    "text": s.text,
                    "position": s.position,
                    "x": s.x,
                    "y": s.y,
                    "locked": s.locked,
                }
                for s in project.subtitles
            ],
            "fact_checks": [
                {
                    "fact_id": f.fact_id,
                    "label": f.label,
                    "value": f.final_value,
                    "confirmed": f.confirmed,
                }
                for f in project.fact_checks
            ],
        },
        # 6. 特效、转场与参数感知
        "06_effects_and_params": effects_view,
        # 7. 项目设置感知
        "07_project_settings": {
            "project_id": project.project_id,
            "title": project.title,
            "theme": project.theme,
            "aspect_ratio": project.aspect_ratio,
            "target_duration_sec": project.target_duration_sec,
            "color_preset": project.color_preset,
            "j_cut_sec": project.j_cut_sec,
            "version": project.version,
            "state_revision": project.state_revision,
        },
        # 8. 当前工作台操作状态感知（选中对象、播放头位置）
        "08_current_ui_state": {
            "playhead_sec": project.ui_state.playhead_sec,
            "selected_type": project.ui_state.selected_type,
            "selected_id": project.ui_state.selected_id,
            "active_track": project.ui_state.active_track,
            "recent_manual_ops": project.ui_state.recent_manual_ops[-5:],
        },
        # 9. 历史操作与双层记忆感知
        "09_history_and_memory": {
            "recent_versions": project.edit_history[-5:],
            "recent_dialogue": recent_dialogue,
            "project_memory": {
                "style_constraints": project_memory.style_constraints,
                "rejected_suggestions": project_memory.rejected_suggestions[-5:],
            },
            "user_global_preferences": {
                "pacing_habit": user_prefs.pacing_habit,
                "transition_habit": user_prefs.transition_habit,
                "default_subtitle_mode": user_prefs.default_subtitle_mode,
                "custom_rules": user_prefs.custom_rules,
            },
        },
        # 10. 工程约束感知（锁定区域、依赖锚点、缺失缺口）
        "10_engineering_constraints": {
            "locked_clip_ids": [c.clip_id for c in project.timeline if c.locked],
            "locked_pip_ids": [p.pip_id for p in project.pip_clips if p.locked],
            "pip_dependencies": [
                {"pip_id": p.pip_id, "anchor_clip_id": p.anchor_clip_id}
                for p in project.pip_clips
                if p.anchor_clip_id
            ],
            "unconfirmed_fact_ids": [f.fact_id for f in project.fact_checks if not f.confirmed],
        },
    }
