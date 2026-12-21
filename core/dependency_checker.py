from __future__ import annotations

from core.models import EDLProject, EditAction


def analyze_action_dependencies(project: EDLProject, actions: list[EditAction]) -> list[EditAction]:
    """
    [理解层 & 决策层] 在任何修改执行前静态扫描编辑对象之间的依赖关系（主轨镜头 ↔ 绑定字幕 ↔ 接缝转场 ↔ 画中画锚点 ↔ 锁定保护），
    为每条 EditAction 自动补充 cascade_effects（连带影响说明）与 risk_level（风险等级）。
    """
    total_dur = project.total_duration_sec

    for act in actions:
        cascades: list[str] = []
        risk = "low"
        p = act.params

        if act.action_type == "remove_clip":
            risk = "medium"
            cid = str(p.get("clip_id", ""))
            idx = next((i for i, c in enumerate(project.timeline) if c.clip_id == cid), -1)
            if idx >= 0:
                clip = project.timeline[idx]
                if clip.locked:
                    risk = "high"
                    cascades.append(f"⚠️ 镜头 {cid} 当前处于锁定保护状态，执行器将自动拦截删除")
                if clip.subtitle_text:
                    cascades.append(f"连带清理：删除 {cid} 绑定的字幕「{clip.subtitle_text}」")
                if clip.transition not in ("cut", "none", ""):
                    cascades.append(f"连带清理：移除 {cid} 尾部关联的「{clip.transition}」转场")
                if idx > 0 and idx == len(project.timeline) - 1:
                    prev_c = project.timeline[idx - 1]
                    if prev_c.transition not in ("cut", "none", ""):
                        cascades.append(f"连带收敛：新末镜 {prev_c.clip_id} 的尾部转场将自动归零")
                anchored_pips = [pp.pip_id for pp in project.pip_clips if pp.anchor_clip_id == cid]
                if anchored_pips:
                    risk = "high"
                    cascades.append(f"连带清理：同步移除绑定在 {cid} 上的画中画 {', '.join(anchored_pips)}")
                new_total = max(0.0, total_dur - clip.effective_duration)
                overflow_pips = [
                    pp.pip_id for pp in project.pip_clips
                    if pp.anchor_clip_id != cid and pp.timeline_end_sec > new_total + 0.05
                ]
                if overflow_pips:
                    cascades.append(f"连带对齐：画中画 {', '.join(overflow_pips)} 超出缩短后总时长，将自动收敛至时间轴内")

        elif act.action_type in ("trim_clip", "set_speed"):
            cid = str(p.get("clip_id", ""))
            clip = project.get_clip(cid) if cid != "ALL" else None
            if clip and clip.locked:
                risk = "high"
                cascades.append(f"⚠️ 镜头 {cid} 已锁定，执行器将跳过该镜头")
            if clip and clip.subtitle_text:
                cascades.append(f"连带对齐：{cid} 绑定的字幕显示时长将随新镜头长度同步伸缩")
            if cid == "ALL":
                risk = "medium"
                locked_cnt = sum(1 for c in project.timeline if c.locked)
                if locked_cnt:
                    cascades.append(f"约束保护：已自动保护 {locked_cnt} 个锁定镜头不被批量变速覆盖")

        elif act.action_type == "clear_subtitles":
            risk = "medium"
            sub_cnt = sum(1 for c in project.timeline if c.subtitle_text)
            if sub_cnt:
                cascades.append(f"连带影响：将一次性清空主轨共 {sub_cnt} 条镜头绑定字幕")

        elif act.action_type == "update_fact":
            fid = str(p.get("fact_id", ""))
            fact = next((f for f in project.fact_checks if f.fact_id == fid), None)
            if fact:
                hit_clips = [c.clip_id for c in project.timeline if fact.final_value and fact.final_value in c.subtitle_text]
                if hit_clips:
                    cascades.append(f"连带同步：自动替换镜头 {', '.join(hit_clips)} 字幕中的对应事实文本")

        elif act.action_type == "reorder_clips":
            risk = "medium"
            cascades.append("连带同步：各镜头绑定的字幕将随镜头一起移动；最末镜尾部转场自动归零")

        act.cascade_effects = cascades
        act.risk_level = risk

    return actions


def enforce_post_mutation_integrity(project: EDLProject) -> list[str]:
    """
    [执行层收尾校验] 在状态修改完成后，确定性地修复所有跨轨依赖一致性（防止孤儿画中画、悬空末镜转场、越界播放头），
    返回实际触发的级联修复日志列表。
    """
    cascade_logs: list[str] = []

    # 1. 最末一个主轨镜头后面不存在下一镜，转场必须归为 cut
    if project.timeline:
        last_clip = project.timeline[-1]
        if last_clip.transition not in ("cut", "none"):
            old_t = last_clip.transition
            last_clip.transition = "cut"
            cascade_logs.append(f"级联收敛：末镜 {last_clip.clip_id} 尾部悬空转场（{old_t}）已自动重置为硬切")

    # 2. 检查画中画轨的锚点存活与总时长边界收敛
    alive_clip_ids = {c.clip_id for c in project.timeline}
    total_dur = project.total_duration_sec
    kept_pips = []
    for pip in project.pip_clips:
        if pip.anchor_clip_id and pip.anchor_clip_id not in alive_clip_ids:
            cascade_logs.append(f"级联清理：画中画 {pip.pip_id} 绑定的主轨镜头 {pip.anchor_clip_id} 已删除，已同步移除该画中画")
            continue
        if total_dur > 0.5 and pip.timeline_start_sec >= total_dur - 0.3:
            pip.timeline_start_sec = round(max(0.0, total_dur - min(pip.effective_duration, total_dur)), 2)
            cascade_logs.append(f"级联对齐：画中画 {pip.pip_id} 起点已收敛至 {pip.timeline_start_sec}s")
        if total_dur > 0.5 and pip.timeline_end_sec > total_dur:
            allowed_dur = max(0.5, total_dur - pip.timeline_start_sec)
            pip.out_sec = round(pip.in_sec + allowed_dur * max(0.25, pip.speed), 2)
            cascade_logs.append(f"级联对齐：画中画 {pip.pip_id} 终点已随总时长收敛至 {total_dur}s")
        kept_pips.append(pip)
    project.pip_clips = kept_pips

    # 3. 播放头越界保护
    if total_dur > 0 and project.ui_state.playhead_sec > total_dur:
        project.ui_state.playhead_sec = total_dur

    return cascade_logs
