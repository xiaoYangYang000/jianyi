from __future__ import annotations

import copy
import json
import uuid
from dataclasses import dataclass

from core.ai_client import AIConfig, chat_json
from core.cross_modal_matcher import CrossModalMatch, compute_cross_modal_matrix
from core.models import EDLProject, FactCheckItem, MediaAsset, NarrativeSegment, SubShot, TimelineClip


@dataclass
class _BeamState:
    chosen_assets: list[str]
    total_score: float
    last_scale: str | None
    last_order: int | None


@dataclass
class _PoolItem:
    subshot: SubShot
    asset: MediaAsset


def _select_best_window(asset: MediaAsset, alloc_sec: float) -> tuple[float, float]:
    dur = max(0.5, asset.duration_sec)
    if dur <= alloc_sec:
        return 0.0, round(dur, 2)

    anchor = dur / 2.0
    if asset.subshots:
        best_sub = max(asset.subshots, key=lambda s: s.quality_score)
        anchor = best_sub.best_timestamp_sec
    elif asset.keyframes:
        best_kf = max(asset.keyframes, key=lambda k: k.sharpness_score)
        anchor = best_kf.timestamp_sec

    half = alloc_sec / 2.0
    in_sec = max(0.0, anchor - half)
    out_sec = min(dur, in_sec + alloc_sec)
    in_sec = max(0.0, out_sec - alloc_sec)
    return round(in_sec, 2), round(out_sec, 2)


def _subshot_window(sub: SubShot, asset: MediaAsset, alloc_sec: float) -> tuple[float, float]:
    """在指定子镜头区间内，围绕最佳清晰时间戳截取 alloc_sec 长度。"""
    seg_len = max(0.4, sub.end_sec - sub.start_sec)
    if seg_len <= alloc_sec:
        return round(sub.start_sec, 2), round(min(asset.duration_sec, sub.end_sec), 2)
    anchor = sub.best_timestamp_sec if sub.start_sec <= sub.best_timestamp_sec <= sub.end_sec else (sub.start_sec + sub.end_sec) / 2.0
    half = alloc_sec / 2.0
    in_s = max(sub.start_sec, anchor - half)
    out_s = min(sub.end_sec, in_s + alloc_sec)
    in_s = max(sub.start_sec, out_s - alloc_sec)
    return round(in_s, 2), round(min(asset.duration_sec, out_s), 2)


def _build_subshot_pool(active_assets: list[MediaAsset]) -> list[_PoolItem]:
    """将所有可用素材拆成统一的子镜头候选池；未体检的长视频自动按 ~3.2s 切分虚拟子镜头。"""
    pool: list[_PoolItem] = []
    for a in active_assets:
        if a.subshots:
            for s in a.subshots:
                pool.append(_PoolItem(subshot=s, asset=a))
        else:
            dur = max(1.0, a.duration_sec)
            n = min(4, max(1, int(round(dur / 3.2))))
            step = dur / float(n)
            for i in range(n):
                st = round(i * step, 2)
                ed = round(min(dur, (i + 1) * step), 2)
                pool.append(
                    _PoolItem(
                        subshot=SubShot(
                            subshot_id=f"{a.asset_id}_v{i + 1:02d}",
                            asset_id=a.asset_id,
                            start_sec=st,
                            end_sec=max(st + 0.5, ed),
                            quality_score=a.quality_score or 75.0,
                            sharpness_score=a.sharpness_score or 75.0,
                            stability_score=a.stability_score or 85.0,
                            exposure_score=a.exposure_score or 85.0,
                            motion_energy=3.0 + i * 0.5,
                            is_shaky_or_blurry=a.is_shaky_or_blurry,
                            best_timestamp_sec=round((st + ed) / 2.0, 2),
                        ),
                        asset=a,
                    )
                )
    return pool


def _plan_pacing_slots(target_duration_sec: float, director_prompt: str, min_clips: int) -> list[tuple[str, float, float]]:
    """
    根据导演指令与目标时长生成 4 段式节奏槽位列表：[(stage_role, slot_dur_sec, speed), ...]
    阶段：intro（铺垫）→ build（推进）→ climax（高潮快切）→ outro（收束）
    """
    p = director_prompt or ""
    if any(k in p for k in ("热血", "高燃", "快切", "动感", "卡点", "炫酷", "加速", "节奏快")):
        # 热血快切风格：高潮单镜 1.0~1.3s + 1.15x 动感加速
        dur_map = {"intro": 2.6, "build": 1.8, "climax": 1.1, "outro": 2.4}
        spd_map = {"intro": 1.0, "build": 1.05, "climax": 1.15, "outro": 1.0}
    elif any(k in p for k in ("温柔", "治愈", "慢节奏", "文艺", "唯美", "安静", "抒情")):
        dur_map = {"intro": 3.4, "build": 2.6, "climax": 1.9, "outro": 3.2}
        spd_map = {"intro": 0.95, "build": 1.0, "climax": 1.0, "outro": 0.95}
    else:
        dur_map = {"intro": 2.8, "build": 2.1, "climax": 1.35, "outro": 2.6}
        spd_map = {"intro": 1.0, "build": 1.0, "climax": 1.1, "outro": 1.0}

    target = max(6.0, min(90.0, float(target_duration_sec)))
    # 保证至少能装下所有可用素材，且在合理范围内形成多镜头穿插
    slots: list[tuple[str, float, float]] = []
    acc = 0.0

    # 1. 开场铺垫 (1~2镜)
    slots.append(("intro", dur_map["intro"], spd_map["intro"]))
    acc += dur_map["intro"]

    # 预留结尾 1 镜
    end_dur = dur_map["outro"]
    mid_budget = max(3.0, target - acc - end_dur)

    # 2. 中段推进 (~50% 中间预算) + 3. 高潮快切 (~50% 中间预算)
    build_budget = mid_budget * 0.48
    climax_budget = mid_budget * 0.52

    b_cnt = max(1, int(round(build_budget / dur_map["build"])))
    c_cnt = max(2, int(round(climax_budget / dur_map["climax"])))

    # 若总槽位数还不够覆盖所有素材，适当扩充中段/高潮槽位
    while (1 + b_cnt + c_cnt + 1) < min_clips and (1 + b_cnt + c_cnt + 1) < 16:
        c_cnt += 1

    # 限制最多 16 个镜头避免过碎
    while (1 + b_cnt + c_cnt + 1) > 16:
        if c_cnt > 2:
            c_cnt -= 1
        elif b_cnt > 1:
            b_cnt -= 1
        else:
            break

    actual_b_dur = round(max(1.2, min(4.0, build_budget / b_cnt)), 2)
    actual_c_dur = round(max(0.85, min(2.2, climax_budget / c_cnt)), 2)

    for _ in range(b_cnt):
        slots.append(("build", actual_b_dur, spd_map["build"]))
    for _ in range(c_cnt):
        slots.append(("climax", actual_c_dur, spd_map["climax"]))
    slots.append(("outro", end_dur, spd_map["outro"]))
    return slots


def _generate_poetic_captions(
    title: str,
    theme: str,
    director_prompt: str,
    ai_config: AIConfig | None,
) -> dict[str, str]:
    """当用户选择「AI 氛围短句」模式时，生成 3 句极简电影感金句（绝不照抄导演指令）。"""
    system_prompt = (
        "你是电影感短视频文案策划。根据作品标题、主题和导演风格需求，创作 3 句极简中文氛围短句（每句 6~12 字，不要照抄用户需求原文），"
        '严格返回 JSON：{"intro":"开场短句","climax":"高潮短句","outro":"结尾短句"}。'
    )
    payload = {"title": title, "theme": theme, "director_prompt": director_prompt}
    res = chat_json(ai_config, system_prompt, json.dumps(payload, ensure_ascii=False), temperature=0.7)
    if res and any(res.get(k) for k in ("intro", "climax", "outro")):
        return {
            "intro": str(res.get("intro", "")).strip()[:18],
            "climax": str(res.get("climax", "")).strip()[:18],
            "outro": str(res.get("outro", "")).strip()[:18],
        }
    return {
        "intro": f"{title} · 迎光出发",
        "climax": "此刻自由，不负热爱",
        "outro": "把这一刻留给时光",
    }


def optimize_shot_sequence(
    segments: list[NarrativeSegment],
    assets: list[MediaAsset],
    match_matrix: dict[tuple[str, str], CrossModalMatch],
    beam_width: int = 12,
) -> list[tuple[NarrativeSegment, MediaAsset, CrossModalMatch]]:
    """[B09] Beam Search 全局镜头序列优化器（去重 + 景别交替节奏 + 拍摄时间序平滑）。"""
    if not segments or not assets:
        return []

    asset_map = {a.asset_id: a for a in assets}
    beams: list[_BeamState] = [_BeamState(chosen_assets=[], total_score=0.0, last_scale=None, last_order=None)]

    for seg in segments:
        next_beams: list[_BeamState] = []
        for state in beams:
            for asset in assets:
                m = match_matrix[(seg.seg_id, asset.asset_id)]
                step_score = m.total_score
                reuse_count = state.chosen_assets.count(asset.asset_id)
                if reuse_count > 0:
                    step_score -= 65.0 * reuse_count
                if state.last_scale is not None:
                    step_score += 8.0 if asset.shot_scale != state.last_scale else -3.0
                if state.last_order is not None:
                    step_score += 5.0 if asset.capture_order >= state.last_order else -4.0

                next_beams.append(
                    _BeamState(
                        chosen_assets=state.chosen_assets + [asset.asset_id],
                        total_score=round(state.total_score + step_score, 2),
                        last_scale=asset.shot_scale,
                        last_order=asset.capture_order,
                    )
                )

        next_beams.sort(key=lambda b: b.total_score, reverse=True)
        beams = next_beams[:beam_width]

    best = beams[0]
    return [(seg, asset_map[aid], match_matrix[(seg.seg_id, aid)]) for seg, aid in zip(segments, best.chosen_assets)]


def build_director_cut_edl(
    title: str,
    theme: str,
    assets: list[MediaAsset],
    director_prompt: str = "",
    subtitle_mode: str = "none",  # none / poetic / narration
    segments: list[NarrativeSegment] | None = None,
    fact_checks: list[FactCheckItem] | None = None,
    target_duration_sec: float = 18.0,
    aspect_ratio: str = "9:16",
    ai_config: AIConfig | None = None,
    project_id: str = "",
) -> EDLProject:
    """
    [简忆 2.0 导演剪辑大脑]
    1. 将所有可用素材拆成子镜头候选池（SubShot Pool）；
    2. 按导演指令生成 4 段式节奏曲线（intro 铺垫 → build 推进 → climax 高潮快切 → outro 收束）；
    3. 强制保证【全素材高覆盖】与【长视频多段打散穿插】（相邻镜头避免来自同一原视频）；
    4. 按 subtitle_mode 决定字幕（none 纯画面 / poetic AI 氛围短句 / narration 口述旁白），绝不把导演指令直接贴成字幕！
    """
    active_assets = [a for a in assets if not a.excluded] or assets
    project = EDLProject(
        project_id=project_id or f"proj_{uuid.uuid4().hex[:8]}",
        title=title,
        theme=theme,
        target_duration_sec=target_duration_sec,
        aspect_ratio=aspect_ratio,
        status="ready",
        director_prompt=director_prompt,
        subtitle_mode=subtitle_mode,
        assets=assets,
        narrative_segments=segments or [],
        fact_checks=fact_checks or [],
    )
    if not active_assets:
        return project

    pool = _build_subshot_pool(active_assets)
    slots = _plan_pacing_slots(target_duration_sec, director_prompt, min_clips=len(active_assets))

    used_subshots: set[str] = set()
    covered_assets: set[str] = set()
    prev_asset_id: str | None = None
    prev_scale: str | None = None
    prev_stage: str | None = None

    poetic_map = (
        _generate_poetic_captions(title, theme, director_prompt, ai_config)
        if subtitle_mode == "poetic"
        else {}
    )
    poetic_used_roles: set[str] = set()

    # 若是口述旁白模式，提前准备均分映射
    nar_segs = segments or []

    for idx, (stage_role, slot_dur, slot_spd) in enumerate(slots):
        best_item: _PoolItem | None = None
        best_score = -1e9
        best_reason = ""

        for item in pool:
            sub = item.subshot
            a = item.asset
            sc = sub.quality_score * 0.45

            # 1. 硬核全素材覆盖加分：尚未出场过的素材获得极高优先权，确保不漏素材！
            if a.asset_id not in covered_assets:
                sc += 120.0

            # 2. 避免同一子镜头重复
            if sub.subshot_id in used_subshots:
                sc -= 90.0

            # 3. 交叉剪辑：相邻两镜尽量不要来自同一原视频（当素材 >= 2 段时）
            if len(active_assets) >= 2 and prev_asset_id == a.asset_id:
                sc -= 50.0

            # 4. 景别交替加分
            if prev_scale and a.shot_scale != prev_scale:
                sc += 10.0

            # 5. 阶段节奏特征偏好
            if stage_role == "intro":
                sc += 18.0 if a.shot_scale == "远景" else 0.0
                sc += sub.stability_score * 0.25
            elif stage_role == "climax":
                # 高潮快切偏好动作能量高、画面冲击力强的子镜头
                sc += min(30.0, sub.motion_energy * 3.5)
                sc += 10.0 if a.shot_scale in ("特写", "中景") else 0.0
            elif stage_role == "outro":
                sc += sub.stability_score * 0.28
                sc += 12.0 if a.shot_scale in ("远景", "中景") else 0.0
            else:
                sc += 10.0 if a.shot_scale in ("中景", "特写") else 0.0

            # 6. 模糊/抖动废片惩罚（但若某素材全片都略糊且未覆盖，仍允许作为备选并标提醒）
            if sub.is_shaky_or_blurry:
                sc -= 45.0

            if sc > best_score:
                best_score = sc
                best_item = item
                stage_cn = {"intro": "开场铺垫", "build": "中段推进", "climax": "高潮快切", "outro": "结尾收束"}[stage_role]
                best_reason = (
                    f"[{stage_cn}] 选中 {a.filename} 子镜头 {sub.subshot_id}（画质 {sub.quality_score} · 动感 {sub.motion_energy} · 景别「{a.shot_scale}」）"
                )

        if best_item is None:
            continue

        used_subshots.add(best_item.subshot.subshot_id)
        covered_assets.add(best_item.asset.asset_id)

        # 计算截取原始时长（考虑倍速，确保剪完有效时长贴合 slot_dur）
        raw_need = round(slot_dur * slot_spd, 2)
        in_s, out_s = _subshot_window(best_item.subshot, best_item.asset, raw_need)

        # 跨阶段切换时使用柔和溶解转场（fade），高潮快切内部使用干脆硬切（cut）
        transition = "fade" if (prev_stage is not None and prev_stage != stage_role and stage_role != "climax") else "cut"

        # 按字幕模式填充字幕（绝不把导演指令原文贴到画面上！）
        sub_txt = ""
        seg_id = ""
        if subtitle_mode == "poetic":
            if stage_role in poetic_map and stage_role not in poetic_used_roles:
                sub_txt = poetic_map[stage_role]
                poetic_used_roles.add(stage_role)
        elif subtitle_mode == "narration" and nar_segs:
            mapped_seg = nar_segs[min(len(nar_segs) - 1, int(idx * len(nar_segs) / max(1, len(slots))))]
            # 仅在该段落首次出现时展示字幕，避免连续多镜重复贴同一句话
            if idx == 0 or mapped_seg.seg_id != project.timeline[-1].seg_id:
                sub_txt = mapped_seg.clean_text
                seg_id = mapped_seg.seg_id

        project.timeline.append(
            TimelineClip(
                clip_id=f"clip_{idx + 1:02d}",
                asset_id=best_item.asset.asset_id,
                in_sec=in_s,
                out_sec=out_s,
                speed=slot_spd,
                subtitle_text=sub_txt,
                seg_id=seg_id,
                narrative_role=stage_role,
                shot_scale=best_item.asset.shot_scale,
                transition=transition,
                title_overlay=title if idx == 0 else "",
                match_score=round(best_score, 1),
                reason=f"{best_reason}；截取 [{in_s}s-{out_s}s] · {slot_spd}x · 转场:{transition}",
            )
        )
        prev_asset_id = best_item.asset.asset_id
        prev_scale = best_item.asset.shot_scale
        prev_stage = stage_role

    project.metrics["optimizer"] = "director_pacing_interleaved"
    project.metrics["asset_coverage"] = f"{len(covered_assets)}/{len(active_assets)}"
    project.metrics["subshot_pool_size"] = len(pool)
    project.metrics["actual_duration_sec"] = project.total_duration_sec
    return project


def build_optimized_edl(
    title: str,
    theme: str,
    assets: list[MediaAsset],
    segments: list[NarrativeSegment],
    fact_checks: list[FactCheckItem],
    target_duration_sec: float = 15.0,
    aspect_ratio: str = "9:16",
    ai_config: AIConfig | None = None,
    project_id: str = "",
) -> EDLProject:
    """兼容旧版口述 1v1 排片入口（供历史 P0 测试与纯口述模式复用）。"""
    active_assets = [a for a in assets if not a.excluded] or assets
    project = EDLProject(
        project_id=project_id or f"proj_{uuid.uuid4().hex[:8]}",
        title=title,
        theme=theme,
        target_duration_sec=target_duration_sec,
        aspect_ratio=aspect_ratio,
        status="ready",
        subtitle_mode="narration",
        assets=assets,
        narrative_segments=segments,
        fact_checks=fact_checks,
    )
    if not active_assets:
        return project

    if not segments:
        return build_director_cut_edl(
            title=title,
            theme=theme,
            assets=assets,
            director_prompt=theme,
            subtitle_mode="none",
            target_duration_sec=target_duration_sec,
            aspect_ratio=aspect_ratio,
            ai_config=ai_config,
            project_id=project_id,
        )

    match_matrix = compute_cross_modal_matrix(segments, active_assets, ai_config=ai_config)
    optimal_pairs = optimize_shot_sequence(segments, active_assets, match_matrix)

    total_est = sum(max(1.5, s.estimated_sec) for s, _, _ in optimal_pairs)
    for idx, (seg, asset, match) in enumerate(optimal_pairs, start=1):
        ratio = max(1.5, seg.estimated_sec) / float(total_est)
        alloc = max(1.8, min(6.5, round(target_duration_sec * ratio, 2)))
        in_s, out_s = _select_best_window(asset, alloc)
        blur_note = "；⚠️疑似低画质，建议检查或替换" if asset.is_shaky_or_blurry else ""
        project.timeline.append(
            TimelineClip(
                clip_id=f"clip_{idx:02d}",
                asset_id=asset.asset_id,
                in_sec=in_s,
                out_sec=out_s,
                speed=1.0,
                subtitle_text=seg.clean_text,
                seg_id=seg.seg_id,
                narrative_role=seg.role,
                shot_scale=asset.shot_scale,
                match_score=match.total_score,
                reason=f"[{seg.role}] {match.explanation}；截取 [{in_s}s-{out_s}s]{blur_note}",
            )
        )

    project.metrics["optimizer"] = "beam_search_global"
    project.metrics["target_duration_sec"] = target_duration_sec
    project.metrics["actual_duration_sec"] = project.total_duration_sec
    return project


def build_alternative_edls(base_edl: EDLProject) -> list[EDLProject]:
    if len(base_edl.timeline) < 2:
        return []
    fast_edl = copy.deepcopy(base_edl)
    fast_edl.title = f"{base_edl.title}（精简快节奏版）"
    for c in fast_edl.timeline:
        c.speed = 1.25
        if (c.out_sec - c.in_sec) > 2.4:
            c.out_sec = round(c.in_sec + 2.4, 2)
    return [fast_edl]
