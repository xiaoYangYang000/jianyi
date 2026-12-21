from __future__ import annotations

from typing import Any

from core.adapters.base import AdapterInput, AdapterManifest, AdapterOutput, CapabilityAdapter
from core.models import EditAction


class ContinuityAuditAdapter(CapabilityAdapter):
    """
    [P1 · 智能剪辑连贯性体检适配器] 借鉴 onetake Continuity Probe 思路：
    自动诊断时间轴中的“PPT 式过长静态镜头”、相邻重复素材、未核实事实卡与画中画字幕遮挡风险，
    输出 0~100 连贯性健康分与可一键采纳的修复 EditAction。
    """

    def manifest(self) -> AdapterManifest:
        return AdapterManifest(
            adapter_id="smart_editing.onetake",
            name="成片连贯性与防呆板体检适配器",
            category="smart_editing",
            source_project="onetake",
            version="1.0.0",
            requires_network=False,
            requires_node=False,
            timeout_sec=5.0,
            supported_presets=["pre_export_audit", "anti_slideshow_fix"],
        )

    def health_check(self) -> tuple[bool, str]:
        return True, "连贯性与防呆板探针就绪"

    def execute(self, req: AdapterInput) -> AdapterOutput:
        tl = req.context_10d.get("03_timeline_structure", {})
        main_clips = tl.get("main_video_track", [])
        pip_clips = tl.get("pip_overlay_track", [])
        subtitles = req.context_10d.get("05_subtitles_and_facts", {}).get("subtitles", [])
        facts = req.context_10d.get("05_subtitles_and_facts", {}).get("fact_checks", [])
        effects = {e["clip_id"]: e for e in req.context_10d.get("06_effects_and_params", [])}

        if not main_clips:
            return AdapterOutput(
                ok=False,
                adapter_id=self.manifest().adapter_id,
                summary="时间线为空，暂无可体检的镜头序列。",
                warnings=["时间线为空"],
            )

        issues: list[dict[str, Any]] = []
        fix_actions: list[dict[str, Any]] = []
        score = 100

        # 1. 检测过长静态“PPT 幻灯片”镜头（>= 4.2s 且无运镜）
        for idx, c in enumerate(main_clips):
            cid = c["clip_id"]
            dur = float(c["duration_sec"])
            motion = str(c.get("camera_motion") or effects.get(cid, {}).get("camera_motion") or "none")
            if dur >= 4.2 and motion == "none":
                score -= 10
                issues.append(
                    {
                        "type": "slideshow_risk",
                        "severity": "medium",
                        "clip_id": cid,
                        "message": f"第 {idx + 1} 镜（{cid}）静止长达 {dur:.1f}s 且无运镜，易产生呆板感",
                    }
                )
                if not c.get("locked"):
                    fix_actions.append(
                        EditAction.create(
                            "set_camera_motion",
                            f"为过长静态镜头 {cid} 叠加「缓慢推进」消除呆板感",
                            {"clip_id": cid, "camera_motion": "zoom_in_slow"},
                        ).__dict__
                    )

        # 2. 检测相邻两镜是否来自同一原素材且未加转场区分
        for i in range(len(main_clips) - 1):
            c1, c2 = main_clips[i], main_clips[i + 1]
            if c1["asset_id"] == c2["asset_id"]:
                trans = effects.get(c1["clip_id"], {}).get("transition_after", "cut")
                if trans in ("cut", "none"):
                    score -= 6
                    issues.append(
                        {
                            "type": "same_asset_jump_cut",
                            "severity": "low",
                            "clip_id": c1["clip_id"],
                            "message": f"第 {i + 1}、{i + 2} 镜连续使用同一素材（{c1['asset_name']}）且为硬切，可能出现跳切感",
                        }
                    )
                    fix_actions.append(
                        EditAction.create(
                            "set_transition",
                            f"在同源相邻镜头 {c1['clip_id']} 后添加柔和叠化过渡",
                            {"clip_id": c1["clip_id"], "transition": "fade", "duration": 0.4},
                        ).__dict__
                    )

        # 3. 检测画中画底部位置与字幕重叠风险
        has_subs = len(subtitles) > 0
        for p in pip_clips:
            if has_subs and p.get("position") in ("bottom-left", "bottom-right"):
                score -= 5
                issues.append(
                    {
                        "type": "pip_subtitle_overlap",
                        "severity": "low",
                        "pip_id": p["pip_id"],
                        "message": f"画中画 {p['pip_id']} 位于底部（{p['position']}），可能接近底部字幕区",
                    }
                )
                if not p.get("locked"):
                    fix_actions.append(
                        EditAction.create(
                            "update_pip",
                            f"将画中画 {p['pip_id']} 移至右上角避让底部字幕区",
                            {"pip_id": p["pip_id"], "position": "top-right"},
                        ).__dict__
                    )

        # 4. 检测未人工确认的事实核对卡
        unconfirmed = [f for f in facts if not f.get("confirmed")]
        if unconfirmed:
            score -= min(18, len(unconfirmed) * 6)
            issues.append(
                {
                    "type": "unconfirmed_facts",
                    "severity": "high",
                    "message": f"存在 {len(unconfirmed)} 项未人工确认的客观事实核对卡，建议导出前确认",
                }
            )

        score = max(40, min(100, score))
        summary = (
            f"成片连贯性体检评分：{score}/100。"
            + (f"发现 {len(issues)} 项可优化点，已生成 {len(fix_actions)} 条一键修复建议。" if issues else "镜头节奏、多轨避让与事实核对均表现优秀，可直接导出！")
        )

        return AdapterOutput(
            ok=True,
            adapter_id=self.manifest().adapter_id,
            summary=summary,
            proposed_actions=fix_actions,
            diagnostics={
                "continuity_score": score,
                "issues_count": len(issues),
                "issues": issues,
                "unconfirmed_facts_count": len(unconfirmed),
            },
        )
