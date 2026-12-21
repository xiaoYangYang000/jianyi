from __future__ import annotations

import base64
import json
import time
from pathlib import Path
from typing import Any

import requests

from core.ai_client import AIConfig, _record_usage
from core.models import EDLProject, MediaAsset


def build_multimodal_index(project: EDLProject) -> dict[str, Any]:
    """
    构建并刷新工程级多模态关联索引（L1 基础信息 + L2 内容索引 + L3 深度视觉缓存 + 时间轴多轨引用关系）。
    该索引在手动修改时间轴（实时同步）与后台异步分析完成后均会毫秒级增量刷新。
    """
    # 统计每段素材当前在时间轴主轨、画中画轨、字幕轨上的跨模态引用关系
    main_refs: dict[str, list[dict[str, Any]]] = {}
    t_cursor = 0.0
    for idx, clip in enumerate(project.timeline):
        dur = clip.effective_duration
        main_refs.setdefault(clip.asset_id, []).append(
            {
                "clip_id": clip.clip_id,
                "order": idx + 1,
                "source_range": [clip.in_sec, clip.out_sec],
                "timeline_range": [round(t_cursor, 2), round(t_cursor + dur, 2)],
                "bound_subtitle": clip.subtitle_text,
                "transition_after": clip.transition,
                "locked": clip.locked,
            }
        )
        t_cursor += dur

    pip_refs: dict[str, list[dict[str, Any]]] = {}
    for pip in project.pip_clips:
        pip_refs.setdefault(pip.asset_id, []).append(
            {
                "pip_id": pip.pip_id,
                "position": pip.position,
                "timeline_range": [pip.timeline_start_sec, pip.timeline_end_sec],
                "anchor_clip_id": pip.anchor_clip_id,
            }
        )

    entries: list[dict[str, Any]] = []
    level_counts = {"L1": 0, "L2": 0, "L3": 0}

    for asset in project.assets:
        lvl = asset.index_level or ("L2" if asset.analyzed else "L1")
        if asset.deep_visual_notes:
            lvl = "L3"
        elif asset.analyzed and lvl == "L1":
            lvl = "L2"
        asset.index_level = lvl
        level_counts[lvl] = level_counts.get(lvl, 0) + 1

        subshot_items = []
        for sub in asset.subshots:
            subshot_items.append(
                {
                    "subshot_id": sub.subshot_id,
                    "range_sec": [sub.start_sec, sub.end_sec],
                    "quality_score": sub.quality_score,
                    "sharpness": sub.sharpness_score,
                    "stability": sub.stability_score,
                    "exposure": sub.exposure_score,
                    "motion_energy": sub.motion_energy,
                    "is_shaky_or_blurry": sub.is_shaky_or_blurry,
                    "scene_summary": sub.scene_summary or asset.scene_summary,
                }
            )

        entries.append(
            {
                "asset_id": asset.asset_id,
                "name": asset.filename,
                "excluded": asset.excluded,
                "index_level": lvl,
                # L1 基础信息层
                "l1_basic": {
                    "duration_sec": asset.duration_sec,
                    "resolution": f"{asset.width}x{asset.height}",
                    "fps": asset.fps,
                    "has_audio": asset.has_audio,
                    "size_kb": round(asset.file_size_bytes / 1024.0, 1),
                },
                # L2 内容索引层
                "l2_content": {
                    "analyzed": asset.analyzed,
                    "shot_scale": asset.shot_scale,
                    "quality_score": asset.quality_score,
                    "sharpness_score": asset.sharpness_score,
                    "stability_score": asset.stability_score,
                    "exposure_score": asset.exposure_score,
                    "is_shaky_or_blurry": asset.is_shaky_or_blurry,
                    "low_quality_reason": asset.low_quality_reason,
                    "visual_tags": asset.visual_tags,
                    "scene_summary": asset.scene_summary,
                    "location_hint": asset.location_hint,
                    "transcript_text": asset.transcript_text,
                    "subshots": subshot_items,
                },
                # L3 深度理解缓存层（按需调用 VLM 后持久化复用）
                "l3_deep": {
                    "has_deep_notes": bool(asset.deep_visual_notes),
                    "deep_visual_notes": asset.deep_visual_notes,
                },
                # 跨模态时间轴绑定状态
                "timeline_bindings": {
                    "is_used_on_main": asset.asset_id in main_refs,
                    "main_clips": main_refs.get(asset.asset_id, []),
                    "pip_clips": pip_refs.get(asset.asset_id, []),
                },
            }
        )

    return {
        "project_id": project.project_id,
        "state_revision": project.state_revision,
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "summary": {
            "total_assets": len(project.assets),
            "active_assets": sum(1 for a in project.assets if not a.excluded),
            "used_on_main_count": len(main_refs),
            "unused_active_assets": [
                a.asset_id for a in project.assets if not a.excluded and a.asset_id not in main_refs
            ],
            "level_counts": level_counts,
        },
        "entries": entries,
    }


def save_multimodal_index(project_dir: Path, project: EDLProject) -> dict[str, Any]:
    idx_data = build_multimodal_index(project)
    out = project_dir / "multimodal_index.json"
    out.write_text(json.dumps(idx_data, ensure_ascii=False, indent=2), encoding="utf-8")
    return idx_data


def load_or_build_multimodal_index(project_dir: Path, project: EDLProject) -> dict[str, Any]:
    out = project_dir / "multimodal_index.json"
    if out.exists():
        try:
            cached = json.loads(out.read_text(encoding="utf-8"))
            if int(cached.get("state_revision", -1)) == int(project.state_revision):
                return cached
        except Exception:
            pass
    return save_multimodal_index(project_dir, project)


def search_multimodal_index(index_data: dict[str, Any], query: str, top_k: int = 4) -> list[dict[str, Any]]:
    """根据用户提问中的语义关键词、画质、动感或口述文本快速检索最相关的候选素材（用于 L2 缩圈）。"""
    q = query.strip().lower()
    entries = [e for e in index_data.get("entries", []) if not e.get("excluded")]
    if not entries:
        return []

    scored: list[tuple[float, dict[str, Any]]] = []
    want_opening = any(k in q for k in ("开场", "开头", "片头", "远景", "铺垫"))
    want_climax = any(k in q for k in ("高潮", "动感", "快切", "精彩", "冲刺"))
    want_low_q = any(k in q for k in ("模糊", "抖", "最差", "画质低", "废片"))

    tokens = [t for t in q.replace("，", " ").replace("。", " ").split() if len(t) >= 1]

    for e in entries:
        l2 = e.get("l2_content", {})
        l3 = e.get("l3_deep", {})
        blob = " ".join(
            [
                str(e.get("name", "")),
                str(l2.get("shot_scale", "")),
                " ".join(l2.get("visual_tags", [])),
                str(l2.get("scene_summary", "")),
                str(l2.get("location_hint", "")),
                str(l2.get("transcript_text", "")),
                str(l3.get("deep_visual_notes", "")),
            ]
        ).lower()

        score = float(l2.get("quality_score", 60.0)) * 0.35
        for ch in set(q):
            if "\u4e00" <= ch <= "\u9fff" and ch in blob:
                score += 4.5
        for tk in tokens:
            if tk in blob:
                score += 18.0

        if want_opening and l2.get("shot_scale") == "远景":
            score += 25.0
        if want_climax:
            max_me = max((float(s.get("motion_energy", 0.0)) for s in l2.get("subshots", [])), default=0.0)
            score += min(30.0, max_me * 0.6)
        if want_low_q:
            score = 120.0 - float(l2.get("quality_score", 60.0))

        scored.append((round(score, 2), e))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [item[1] for item in scored[:top_k]]


def run_on_demand_l3_vlm(
    asset: MediaAsset,
    task_query: str,
    ai_config: AIConfig | None,
) -> str:
    """
    [第三层：按需深度视觉理解]
    仅当用户针对具体画面细节提问且该素材尚未拥有 L3 深度缓存时，才抽取最多 2 张代表帧调用 VLM 精读并缓存。
    """
    if asset.deep_visual_notes:
        return asset.deep_visual_notes

    if ai_config is None or not ai_config.is_vlm_ready or not asset.keyframes:
        # 离线高可读特征汇总兜底
        sub_desc = f"共 {len(asset.subshots) or 1} 个子镜头"
        best_t = asset.subshots[0].best_timestamp_sec if asset.subshots else 0.0
        note = (
            f"素材「{asset.filename}」景别为{asset.shot_scale}，综合画质 {asset.quality_score}/100"
            f"（清晰度 {asset.sharpness_score}、稳定性 {asset.stability_score}），{sub_desc}，"
            f"最佳稳定高光时刻约在 {best_t}s 附近。"
        )
        return note

    content_parts: list[dict[str, Any]] = []
    for kf in asset.keyframes[:2]:
        p = Path(kf.image_path)
        if p.exists():
            b64 = base64.b64encode(p.read_bytes()).decode("ascii")
            content_parts.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})

    if not content_parts:
        return asset.scene_summary

    content_parts.append(
        {
            "type": "text",
            "text": (
                f"用户当前剪辑关注点：「{task_query}」。"
                "请用 60 字以内精确描述该视频片段的构图主体、光线氛围、动作亮点及适合放在短片哪个位置（如开场/高潮/收尾）。"
            ),
        }
    )
    try:
        resp = requests.post(
            f"{ai_config.normalized_base_url}/chat/completions",
            headers={"Authorization": f"Bearer {ai_config.api_key}", "Content-Type": "application/json"},
            json={
                "model": ai_config.vlm_model,
                "temperature": 0.2,
                "max_tokens": 180,
                "messages": [{"role": "user", "content": content_parts}],
            },
            timeout=25,
        )
        if resp.status_code == 200:
            body = resp.json()
            _record_usage("vlm_l3", ai_config.vlm_model, body)
            txt = str(body["choices"][0]["message"]["content"]).strip()
            if txt:
                asset.deep_visual_notes = txt
                asset.index_level = "L3"
                return txt
    except Exception:
        pass
    return asset.scene_summary
