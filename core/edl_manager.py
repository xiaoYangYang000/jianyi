from __future__ import annotations

import copy
import json
import re
import uuid
from typing import Any

from core.ai_client import AIConfig, chat_json
from core.dependency_checker import analyze_action_dependencies, enforce_post_mutation_integrity
from core.models import (
    DEFAULT_SUBTITLE_STYLE,
    EDLProject,
    EditAction,
    PipClip,
    SUPPORTED_EDIT_ACTIONS,
    SubtitleItem,
    TimelineClip,
    VALID_CAMERA_MOTIONS,
    VALID_COLOR_PRESETS,
    VALID_PIP_POSITIONS,
    VALID_SUBTITLE_ITEM_POSITIONS,
    VALID_SUBTITLE_POSITIONS,
    VALID_SUBTITLE_SIZES,
    VALID_SUBTITLE_STYLES,
    VALID_TRANSITIONS,
)


def validate_edl(project: EDLProject) -> list[str]:
    """[执行层合法性校验] 严格校验主轨、画中画轨、转场与倍速合法性，返回错误列表（空列表表示完全合法）。"""
    errors: list[str] = []
    if not project.timeline:
        errors.append("时间线为空（timeline 至少需要包含 1 个片段）。")
        return errors

    seen_ids: set[str] = set()
    for clip in project.timeline:
        if clip.clip_id in seen_ids:
            errors.append(f"存在重复的 clip_id：{clip.clip_id}")
        seen_ids.add(clip.clip_id)

        asset = project.get_asset(clip.asset_id)
        if asset is None:
            errors.append(f"片段 {clip.clip_id} 引用了不存在的素材 {clip.asset_id}")
            continue
        if clip.in_sec < 0:
            errors.append(f"片段 {clip.clip_id} 的 in_sec ({clip.in_sec}) 小于 0")
        if clip.out_sec <= clip.in_sec + 0.1:
            errors.append(f"片段 {clip.clip_id} 的截取区间无效：[{clip.in_sec}, {clip.out_sec}]")
        if clip.out_sec > asset.duration_sec + 0.15:
            errors.append(f"片段 {clip.clip_id} 的 out_sec ({clip.out_sec}) 超出素材时长 ({asset.duration_sec}s)")
        if not (0.5 <= clip.speed <= 2.0):
            errors.append(f"片段 {clip.clip_id} 的倍速 ({clip.speed}) 超出安全区间 [0.5, 2.0]")
        if clip.transition not in VALID_TRANSITIONS:
            errors.append(f"片段 {clip.clip_id} 的转场类型无效：{clip.transition}")
        if clip.camera_motion not in VALID_CAMERA_MOTIONS:
            errors.append(f"片段 {clip.clip_id} 的运镜类型无效：{clip.camera_motion}")
        if clip.color_preset and clip.color_preset not in VALID_COLOR_PRESETS:
            errors.append(f"片段 {clip.clip_id} 的画面风格预设无效：{clip.color_preset}")

    if project.color_preset not in VALID_COLOR_PRESETS:
        errors.append(f"工程全局画面风格预设无效：{project.color_preset}")
    if not (0.0 <= project.j_cut_sec <= 1.0):
        errors.append(f"工程 J-Cut 声画错位时长 ({project.j_cut_sec}) 超出安全区间 [0.0, 1.0]")

    seen_pips: set[str] = set()
    for pip in project.pip_clips:
        if pip.pip_id in seen_pips:
            errors.append(f"存在重复的 pip_id：{pip.pip_id}")
        seen_pips.add(pip.pip_id)
        asset = project.get_asset(pip.asset_id)
        if asset is None:
            errors.append(f"画中画 {pip.pip_id} 引用了不存在的素材 {pip.asset_id}")
            continue
        if pip.in_sec < 0 or pip.out_sec <= pip.in_sec + 0.1:
            errors.append(f"画中画 {pip.pip_id} 的截取区间无效：[{pip.in_sec}, {pip.out_sec}]")
        if pip.out_sec > asset.duration_sec + 0.15:
            errors.append(f"画中画 {pip.pip_id} 超出源素材时长 ({asset.duration_sec}s)")
        if not (0.15 <= pip.scale <= 0.85):
            errors.append(f"画中画 {pip.pip_id} 缩放比例 ({pip.scale}) 超出安全区间 [0.15, 0.85]")

    return errors


def parse_nl_edit_actions(
    project: EDLProject,
    instruction: str,
    ai_config: AIConfig | None = None,
) -> list[EditAction]:
    """将自然语言修改指令翻译为受约束的 EditAction 列表（带依赖级联影响标注）。"""
    llm_acts = _try_llm_actions(project, instruction, ai_config)
    acts = llm_acts if llm_acts else _parse_offline_actions(project, instruction)
    return analyze_action_dependencies(project, acts)


def _try_llm_actions(project: EDLProject, instruction: str, ai_config: AIConfig | None) -> list[EditAction]:
    system_prompt = (
        "你是短视频 EDL 受约束操作编译器。绝不直接改写整个工程，只能输出白名单 EditAction JSON：\n"
        '{"actions":[{"action_type":"trim_clip|split_clip|set_speed|remove_clip|add_clip|reorder_clips|'
        'update_subtitle|clear_subtitles|update_fact|replace_clip_asset|toggle_lock|set_transition|'
        'add_pip|update_pip|remove_pip|update_project_settings|apply_style_preset|set_camera_motion","description":"清晰中文说明","params":{...}}]}。\n'
        "参数规范：\n"
        '- trim_clip: {"clip_id":"clip_01", "in_sec":0.0, "out_sec":2.0}\n'
        '- split_clip: {"clip_id":"clip_01", "split_offset_sec":1.5}\n'
        '- set_speed: {"clip_id":"clip_01 或 ALL", "speed":1.25}\n'
        '- remove_clip: {"clip_id":"clip_03"}\n'
        '- add_clip: {"asset_id":"asset_02", "in_sec":0.0, "out_sec":2.8, "insert_index":-1}\n'
        '- reorder_clips: {"clip_ids":["clip_02","clip_01",...]}\n'
        '- set_transition: {"clip_id":"clip_01 或 ALL", "transition":"cut|fade|fadeblack|slide", "duration":0.45}\n'
        '- add_pip: {"asset_id":"asset_03", "timeline_start_sec":4.0, "duration_sec":2.5, "position":"top-right|bottom-right|top-left|bottom-left|center", "scale":0.34}\n'
        '- update_pip: {"pip_id":"pip_01", "timeline_start_sec":5.0, "position":"bottom-right", "scale":0.35}\n'
        '- remove_pip: {"pip_id":"pip_01"}\n'
        '- update_subtitle: {"clip_id":"clip_01", "subtitle_text":"新字幕"}\n'
        '- clear_subtitles: {}\n'
        '- update_fact: {"fact_id":"fact_xxx", "new_value":"25元"}\n'
        '- toggle_lock: {"clip_id":"clip_01", "locked":true}\n'
        '- update_project_settings: {"aspect_ratio":"9:16|16:9|1:1", "bgm_ducking":true, "keep_original_audio":true}\n'
        '- apply_style_preset: {"color_preset":"none|cinematic_teal|film_warm|docu_clean|vintage_fade|vivid_pop", "j_cut_sec":0.35, "clip_id":"ALL 或 clip_01"}\n'
        '- set_camera_motion: {"clip_id":"clip_01 或 ALL", "camera_motion":"none|zoom_in_slow|zoom_out_slow|pan_left|pan_right"}\n'
        "若用户说“它/这个片段/这里”，必须优先结合 ui_state 中的 selected_id 与 playhead_sec 解析！严禁编造不存在的 ID。"
    )
    ctx = {
        "instruction": instruction,
        "ui_state": {
            "playhead_sec": project.ui_state.playhead_sec,
            "selected_type": project.ui_state.selected_type,
            "selected_id": project.ui_state.selected_id,
        },
        "timeline": [
            {
                "clip_id": c.clip_id,
                "asset_id": c.asset_id,
                "in_sec": c.in_sec,
                "out_sec": c.out_sec,
                "duration": c.effective_duration,
                "speed": c.speed,
                "transition": c.transition,
                "locked": c.locked,
                "subtitle_text": c.subtitle_text,
            }
            for c in project.timeline
        ],
        "pip_clips": [
            {
                "pip_id": p.pip_id,
                "asset_id": p.asset_id,
                "timeline_start_sec": p.timeline_start_sec,
                "position": p.position,
                "scale": p.scale,
            }
            for p in project.pip_clips
        ],
        "assets": [
            {
                "asset_id": a.asset_id,
                "filename": a.filename,
                "duration_sec": a.duration_sec,
                "quality_score": a.quality_score,
                "is_shaky_or_blurry": a.is_shaky_or_blurry,
            }
            for a in project.assets
            if not a.excluded
        ],
        "fact_checks": [
            {"fact_id": f.fact_id, "category": f.category, "value": f.final_value}
            for f in project.fact_checks
        ],
    }
    res = chat_json(ai_config, system_prompt, json.dumps(ctx, ensure_ascii=False))
    if not res or not isinstance(res.get("actions"), list):
        return []

    out: list[EditAction] = []
    for raw in res["actions"]:
        atype = str(raw.get("action_type", ""))
        if atype in SUPPORTED_EDIT_ACTIONS:
            out.append(EditAction.create(atype, str(raw.get("description", atype)), dict(raw.get("params", {}))))
    return out


def _resolve_target_clip_from_text_or_ui(project: EDLProject, text: str) -> TimelineClip | None:
    """结合文本序号或机制 A 的 ui_state（当前选中片段/播放头位置）精准定位目标主轨镜头。"""
    m = re.search(r"第\s*(\d+)\s*(?:段|镜|个)", text)
    if m:
        idx = int(m.group(1)) - 1
        if 0 <= idx < len(project.timeline):
            return project.timeline[idx]
    if "开头" in text or "第一段" in text or "第一镜" in text:
        return project.timeline[0] if project.timeline else None
    if "最后" in text or "结尾" in text:
        return project.timeline[-1] if project.timeline else None
    if project.ui_state.selected_type == "clip" and project.ui_state.selected_id:
        found = project.get_clip(project.ui_state.selected_id)
        if found:
            return found
    # 按播放头所在位置兜底定位
    acc = 0.0
    for c in project.timeline:
        if acc <= project.ui_state.playhead_sec <= acc + c.effective_duration:
            return c
        acc += c.effective_duration
    return project.timeline[0] if project.timeline else None


def _parse_offline_actions(project: EDLProject, instruction: str) -> list[EditAction]:
    text = instruction.strip()
    actions: list[EditAction] = []

    # 1. 删除模糊/太晃镜头
    if any(k in text for k in ("删掉太晃", "删除太晃", "删掉模糊", "删除模糊", "去掉废片", "删掉废片")):
        bad_assets = {a.asset_id for a in project.assets if a.is_shaky_or_blurry}
        for c in project.timeline:
            if c.asset_id in bad_assets:
                actions.append(EditAction.create("remove_clip", f"删除疑似模糊/抖动片段 {c.clip_id}", {"clip_id": c.clip_id}))

    # 2. 删除指定或当前选中片段/画中画
    if any(k in text for k in ("删掉", "删除", "去掉")) and not actions:
        if "画中画" in text and project.pip_clips:
            target_pip = (
                project.get_pip(project.ui_state.selected_id)
                if project.ui_state.selected_type == "pip"
                else project.pip_clips[-1]
            )
            if target_pip:
                actions.append(EditAction.create("remove_pip", f"删除画中画 {target_pip.pip_id}", {"pip_id": target_pip.pip_id}))
        else:
            hit_explicit = False
            for m in re.finditer(r"(?:删掉|删除|去掉)第\s*(\d+)\s*(?:段|镜|个)", text):
                hit_explicit = True
                idx = int(m.group(1)) - 1
                if 0 <= idx < len(project.timeline):
                    cid = project.timeline[idx].clip_id
                    actions.append(EditAction.create("remove_clip", f"删除第 {idx + 1} 镜（{cid}）", {"clip_id": cid}))
            if not hit_explicit and any(k in text for k in ("它", "这个", "这段", "最后")):
                tc = _resolve_target_clip_from_text_or_ui(project, text)
                if tc:
                    actions.append(EditAction.create("remove_clip", f"删除选中片段 {tc.clip_id}", {"clip_id": tc.clip_id}))

    # 3. 转场控制（若明确说“运镜”且未提“转场”，则交给运镜规则处理，避免“推进运镜”误触发推进转场）
    has_trans_kw = any(k in text for k in ("转场", "叠化", "闪黑", "硬切")) or (
        "推进" in text and "运镜" not in text
    )
    if has_trans_kw:
        t_type = "fade"
        t_label = "柔和叠化"
        if "闪黑" in text:
            t_type, t_label = "fadeblack", "闪黑过渡"
        elif "推进" in text or "滑动" in text:
            t_type, t_label = "slide", "推进转场"
        elif any(k in text for k in ("无转场", "去掉转场", "取消转场", "硬切")):
            t_type, t_label = "cut", "无转场硬切"

        if any(k in text for k in ("所有", "全部", "全片")):
            actions.append(
                EditAction.create("set_transition", f"全片镜头接缝设为「{t_label}」", {"clip_id": "ALL", "transition": t_type, "duration": 0.45})
            )
        else:
            tc = _resolve_target_clip_from_text_or_ui(project, text)
            if tc:
                actions.append(
                    EditAction.create("set_transition", f"将 {tc.clip_id} 后接缝设为「{t_label}」", {"clip_id": tc.clip_id, "transition": t_type, "duration": 0.45})
                )

    # 4. 画中画添加
    if "画中画" in text and any(k in text for k in ("加", "添", "放", "插入")):
        pos = "top-right"
        if "右下" in text:
            pos = "bottom-right"
        elif "左上" in text:
            pos = "top-left"
        elif "左下" in text:
            pos = "bottom-left"
        elif "居中" in text:
            pos = "center"
        t_m = re.search(r"第?\s*(\d+(?:\.\d+)?)\s*秒", text)
        start_s = float(t_m.group(1)) if t_m else round(project.ui_state.playhead_sec, 2)
        # 选素材：若用户当前在素材库选中了某素材则优先用它，否则用最后一段有效素材
        chosen_asset = (
            project.get_asset(project.ui_state.selected_id)
            if project.ui_state.selected_type == "asset"
            else None
        )
        active_assets = [a for a in project.assets if not a.excluded]
        if not chosen_asset and active_assets:
            m_a = re.search(r"素材\s*(\d+)", text)
            if m_a and 0 <= int(m_a.group(1)) - 1 < len(active_assets):
                chosen_asset = active_assets[int(m_a.group(1)) - 1]
            else:
                chosen_asset = active_assets[-1]
        if chosen_asset:
            actions.append(
                EditAction.create(
                    "add_pip",
                    f"在 {start_s}s 处添加画中画「{chosen_asset.filename}」（{pos}）",
                    {
                        "asset_id": chosen_asset.asset_id,
                        "timeline_start_sec": start_s,
                        "duration_sec": min(2.8, chosen_asset.duration_sec),
                        "position": pos,
                        "scale": 0.34,
                    },
                )
            )

    # 5. 分割镜头
    if "分割" in text or "切开" in text:
        tc = _resolve_target_clip_from_text_or_ui(project, text)
        if tc:
            actions.append(EditAction.create("split_clip", f"将片段 {tc.clip_id} 对半分割", {"clip_id": tc.clip_id}))

    # 6. 锁定/解锁
    if "锁定" in text or "锁住" in text or "不要动" in text:
        tc = _resolve_target_clip_from_text_or_ui(project, text)
        if tc:
            actions.append(EditAction.create("toggle_lock", f"锁定保护片段 {tc.clip_id}", {"clip_id": tc.clip_id, "locked": True}))
    elif "解锁" in text:
        tc = _resolve_target_clip_from_text_or_ui(project, text)
        if tc:
            actions.append(EditAction.create("toggle_lock", f"解锁片段 {tc.clip_id}", {"clip_id": tc.clip_id, "locked": False}))

    # 7. 倍速控制
    spd_m = re.search(r"(\d+(?:\.\d+)?)\s*(?:倍速|倍|x)", text, re.IGNORECASE)
    if any(k in text for k in ("加快", "提速", "节奏快", "倍速", "放慢", "慢一点")):
        default_spd = 0.8 if ("放慢" in text or "慢一点" in text) else 1.25
        spd = max(0.5, min(2.0, float(spd_m.group(1)) if spd_m else default_spd))
        if any(k in text for k in ("全片", "所有", "整体")) and not any(k in text for k in ("开头", "第", "它", "这个", "这段")):
            actions.append(EditAction.create("set_speed", f"全片节奏调整为 {spd}x", {"clip_id": "ALL", "speed": spd}))
        else:
            tc = _resolve_target_clip_from_text_or_ui(project, text)
            if tc:
                actions.append(EditAction.create("set_speed", f"片段 {tc.clip_id} 倍速调整为 {spd}x", {"clip_id": tc.clip_id, "speed": spd}))

    # 8. 缩短/裁剪时长
    trim_m = re.search(r"(?:缩短|剪短|改为|缩成|缩到)\s*到?\s*(\d+(?:\.\d+)?)\s*秒", text)
    if trim_m:
        dur = max(0.6, float(trim_m.group(1)))
        tc = _resolve_target_clip_from_text_or_ui(project, text)
        if tc:
            actions.append(
                EditAction.create(
                    "trim_clip",
                    f"将 {tc.clip_id} 时长裁剪为 {dur}s",
                    {"clip_id": tc.clip_id, "in_sec": tc.in_sec, "out_sec": round(tc.in_sec + dur * tc.speed, 2)},
                )
            )
    else:
         delta_m = re.search(r"缩短\s*([一二两1-9](?:\.\d+)?)\s*秒", text)
         if delta_m:
             raw_n = delta_m.group(1)
             cn_map = {"一": 1.0, "二": 2.0, "两": 2.0}
             delta = cn_map.get(raw_n, float(raw_n) if raw_n not in cn_map else 1.0)
             tc = _resolve_target_clip_from_text_or_ui(project, text)
             if tc:
                 new_dur = max(0.8, tc.effective_duration - delta)
                 actions.append(
                     EditAction.create(
                         "trim_clip",
                         f"将 {tc.clip_id} 缩短 {delta}s（裁剪至 {new_dur:.1f}s）",
                         {"clip_id": tc.clip_id, "in_sec": tc.in_sec, "out_sec": round(tc.in_sec + new_dur * tc.speed, 2)},
                     )
                 )

    # 9. 移动顺序（如“把第2段移到开头”）
    move_head = re.search(r"第\s*(\d+)\s*(?:段|镜|个).*?(?:移到|放到)(?:开头|最前|第一)", text)
    if move_head:
        idx = int(move_head.group(1)) - 1
        if 0 < idx < len(project.timeline):
            ids = [c.clip_id for c in project.timeline]
            moved = ids.pop(idx)
            ids.insert(0, moved)
            actions.append(EditAction.create("reorder_clips", f"将 {moved} 移动至片头第 1 位", {"clip_ids": ids}))

    # 10. 清空、显隐、样式切换或修改字幕 / 事实核对
    if any(k in text for k in ("清空字幕", "清空全部字幕", "去掉所有字幕")):
        actions.append(EditAction.create("clear_subtitles", "清空主轨全部画面字幕", {}))
    elif any(k in text for k in ("隐藏字幕", "关闭字幕", "先不显示字幕")):
        actions.append(
            EditAction.create("update_project_settings", "隐藏全片字幕显示（保留文案）", {"subtitle_style": {"visible": False}})
        )
    elif any(k in text for k in ("显示字幕", "打开字幕", "恢复字幕")):
        actions.append(
            EditAction.create("update_project_settings", "恢复全片字幕显示", {"subtitle_style": {"visible": True}})
        )

    if "字幕" in text:
        sub_style_patch: dict[str, Any] = {}
        sub_style_desc: list[str] = []
        if any(k in text for k in ("白字描边", "极简白字", "描边")):
            sub_style_patch["preset"] = "clean_outline"
            sub_style_patch["visible"] = True
            sub_style_desc.append("样式设为「极简白字描边」")
        elif any(k in text for k in ("电影感", "细体", "影院")):
            sub_style_patch["preset"] = "cinema_thin"
            sub_style_patch["visible"] = True
            sub_style_desc.append("样式设为「电影感细体」")
        elif any(k in text for k in ("黑底", "胶囊")):
            sub_style_patch["preset"] = "dark_pill"
            sub_style_patch["visible"] = True
            sub_style_desc.append("样式设为「柔和黑底胶囊」")
        elif any(k in text for k in ("暖黄", "港风", "胶片黄")):
            sub_style_patch["preset"] = "warm_film"
            sub_style_patch["visible"] = True
            sub_style_desc.append("样式设为「经典暖黄胶片」")
        if any(k in text for k in ("调大", "大一点", "大号")):
            sub_style_patch["font_size"] = "large"
            sub_style_desc.append("字号调大")
        elif any(k in text for k in ("调小", "小一点", "小号")):
            sub_style_patch["font_size"] = "small"
            sub_style_desc.append("字号调小")
        if any(k in text for k in ("往上", "调高", "避让")):
            sub_style_patch["position"] = "raised"
            sub_style_desc.append("位置上移避让底部区")
        if sub_style_patch:
            actions.append(
                EditAction.create("update_project_settings", "字幕" + "、".join(sub_style_desc), {"subtitle_style": sub_style_patch})
            )

    price_m = re.search(r"价格.*?(?:改成|改为|其实是|修正为)\s*(\d+(?:\.\d+)?)\s*(?:元|块)", text)
    if price_m:
        new_val = f"{price_m.group(1)}元"
        p_facts = [f for f in project.fact_checks if f.category == "price"] or project.fact_checks
        if p_facts:
            f = p_facts[0]
            actions.append(
                EditAction.create("update_fact", f"核对事实：{f.final_value} → {new_val}（同步字幕）", {"fact_id": f.fact_id, "new_value": new_val})
            )

    add_sub_m = re.search(r"(?:顶部|上方|居中|底部)?(?:加|添加|插入)一条(?:独立)?(?:字幕|标签|标题)[：:\s]*(.+)$", text)
    if add_sub_m:
        sub_txt = add_sub_m.group(1).strip(" 。\"'“”")
        if sub_txt:
            pos = "top" if any(k in text for k in ("顶部", "上方")) else ("center" if "居中" in text else "bottom")
            st = round(project.ui_state.playhead_sec, 2)
            ed = round(min(max(project.total_duration_sec, st + 3.0), st + 3.5), 2)
            actions.append(
                EditAction.create(
                    "add_subtitle_item",
                    f"在 {st}s~{ed}s 添加独立字幕「{sub_txt}」（{pos}）",
                    {"text": sub_txt, "start_sec": st, "end_sec": ed, "position": pos},
                )
            )

    sub_m = re.search(r"字幕(?:改成|改为)[：:\s]*(.+)$", text)
    if sub_m and not actions:
        new_sub = sub_m.group(1).strip(" 。\"'“”")
        tc = _resolve_target_clip_from_text_or_ui(project, text)
        if tc and new_sub:
            actions.append(EditAction.create("update_subtitle", f"更新 {tc.clip_id} 字幕为「{new_sub}」", {"clip_id": tc.clip_id, "subtitle_text": new_sub}))

    # 11. 画幅设置
    for ratio_tok, ratio_val in (("竖屏", "9:16"), ("9:16", "9:16"), ("横屏", "16:9"), ("16:9", "16:9"), ("方形", "1:1"), ("1:1", "1:1")):
        if ratio_tok in text and any(k in text for k in ("画幅", "比例", "改成", "切换", "导出")):
            actions.append(EditAction.create("update_project_settings", f"切换工程画幅比例为 {ratio_val}", {"aspect_ratio": ratio_val}))
            break

    # 12. 画面风格与 J-Cut 声画错位（适配 lemo-opuscar）
    style_map = (
        (("电影感", "青橙", "冷调电影"), "cinematic_teal", "电影青橙风格"),
        (("胶片", "暖调", "复古暖"), "film_warm", "胶片暖调风格"),
        (("纪实", "纪录片", "自然清透"), "docu_clean", "纪实自然风格"),
        (("复古", "褪色", "怀旧"), "vintage_fade", "复古褪色风格"),
        (("鲜艳", "高饱和", "通透"), "vivid_pop", "鲜艳通透风格"),
        (("原色", "取消调色", "恢复默认色彩"), "none", "原片自然色彩"),
    )
    style_params: dict[str, Any] = {}
    style_desc_parts: list[str] = []
    for kws, preset_id, preset_label in style_map:
        if any(k in text for k in kws) and any(v in text for v in ("风格", "调色", "色调", "滤镜", "色彩", "套用", "改成", "恢复", "取消")):
            style_params["color_preset"] = preset_id
            style_desc_parts.append(f"画面风格设为「{preset_label}」")
            break
    jcut_m = re.search(r"(?:j-?cut|声画错位|声音提前).*?(\d+(?:\.\d+)?)\s*秒", text, re.IGNORECASE)
    if jcut_m:
        j_val = round(max(0.0, min(0.8, float(jcut_m.group(1)))), 2)
        style_params["j_cut_sec"] = j_val
        style_desc_parts.append(f"开启 {j_val}s J-Cut 声画错位")
    elif any(k in text.lower() for k in ("j-cut", "jcut")) or "声画错位" in text:
        j_val = 0.0 if any(k in text for k in ("关闭", "取消", "去掉")) else 0.35
        style_params["j_cut_sec"] = j_val
        style_desc_parts.append("关闭 J-Cut 声画错位" if j_val == 0.0 else "开启 0.35s J-Cut 声画错位")
    if style_params:
        actions.append(EditAction.create("apply_style_preset", "，".join(style_desc_parts), style_params))

    # 13. 镜头微运镜控制（适配 video-shotcraft）
    motion_map = (
        (("推进", "缓推", "拉近", "放大运镜"), "zoom_in_slow", "缓慢推进 (zoom_in_slow)"),
        (("拉远", "缓拉", "缩小运镜"), "zoom_out_slow", "缓慢拉远 (zoom_out_slow)"),
        (("左移", "左摇"), "pan_left", "平滑左摇 (pan_left)"),
        (("右移", "右摇"), "pan_right", "平滑右摇 (pan_right)"),
        (("取消运镜", "固定镜头", "无运镜"), "none", "固定机位 (none)"),
    )
    if any(k in text for k in ("运镜", "缓推", "缓拉", "拉近", "拉远", "左摇", "右摇", "固定镜头")):
        for kws, m_id, m_label in motion_map:
            if any(k in text for k in kws):
                if any(k in text for k in ("全片", "所有", "全部")) and not any(k in text for k in ("第", "开头", "它", "这个")):
                    actions.append(EditAction.create("set_camera_motion", f"全片镜头运镜设为「{m_label}」", {"clip_id": "ALL", "camera_motion": m_id}))
                else:
                    tc = _resolve_target_clip_from_text_or_ui(project, text)
                    if tc:
                        actions.append(EditAction.create("set_camera_motion", f"镜头 {tc.clip_id} 运镜设为「{m_label}」", {"clip_id": tc.clip_id, "camera_motion": m_id}))
                break

    return actions


class EDLVersionManager:
    """
    [执行层核心] 统一确定性操作执行引擎与不可变多版本栈管理器。
    所有修改（手动工作台操作 / AI 直接执行 / 多步方案局部采纳）均通过此引擎校验、执行依赖级联修复、递增 state_revision 并记录快照。
    """

    def __init__(self, initial_project: EDLProject) -> None:
        if initial_project.timeline:
            errors = validate_edl(initial_project)
            if errors:
                raise ValueError(f"初始 EDL 校验失败：{'；'.join(errors)}")
        self._snapshots: dict[int, EDLProject] = {initial_project.version: copy.deepcopy(initial_project)}
        self._current_version: int = initial_project.version

    @property
    def current(self) -> EDLProject:
        return self._snapshots[self._current_version]

    @property
    def versions(self) -> list[int]:
        return sorted(self._snapshots.keys())

    def get_version(self, version: int) -> EDLProject:
        if version not in self._snapshots:
            raise KeyError(f"版本 v{version} 不存在")
        return self._snapshots[version]

    def apply_actions(
        self,
        actions: list[EditAction],
        instruction: str = "",
    ) -> tuple[EDLProject, list[str], list[str]]:
        """
        原子化执行已勾选的受约束 EditAction 列表，返回 (新 EDLProject, 已应用操作摘要, 警告/跳过说明)。
        自动执行跨轨依赖级联修复并递增 state_revision。
        """
        candidate = copy.deepcopy(self.current)
        applied: list[str] = []
        warnings: list[str] = []

        for act in actions:
            if not act.enabled:
                continue
            p = act.params

            if act.action_type == "remove_clip":
                cid = p.get("clip_id")
                target = next((c for c in candidate.timeline if c.clip_id == cid), None)
                if not target:
                    continue
                if target.locked:
                    warnings.append(f"片段 {cid} 已锁定，已跳过删除。")
                    continue
                if len(candidate.timeline) <= 1:
                    warnings.append(f"时间线仅剩最后 1 个片段 {cid}，不允许删空。")
                    continue
                candidate.timeline = [c for c in candidate.timeline if c.clip_id != cid]
                applied.append(act.description or f"删除镜头 {cid}")

            elif act.action_type == "split_clip":
                cid = p.get("clip_id")
                idx = next((i for i, c in enumerate(candidate.timeline) if c.clip_id == cid), -1)
                if idx >= 0:
                    target = candidate.timeline[idx]
                    if target.locked:
                        warnings.append(f"片段 {cid} 已锁定，跳过分割。")
                        continue
                    raw_span = target.out_sec - target.in_sec
                    if raw_span < 1.0:
                        warnings.append(f"片段 {cid} 时长过短（{raw_span:.1f}s），无法继续分割。")
                        continue
                    offset = float(p.get("split_offset_sec", raw_span / 2.0))
                    mid_sec = round(min(target.out_sec - 0.4, max(target.in_sec + 0.4, target.in_sec + offset)), 2)
                    second_clip = copy.deepcopy(target)
                    second_clip.clip_id = f"clip_{uuid.uuid4().hex[:5]}"
                    second_clip.in_sec = mid_sec
                    second_clip.out_sec = target.out_sec
                    second_clip.subtitle_text = ""
                    second_clip.title_overlay = ""
                    target.out_sec = mid_sec
                    target.transition = "cut"
                    candidate.timeline.insert(idx + 1, second_clip)
                    applied.append(act.description or f"在 {mid_sec}s 处分割镜头 {cid}")

            elif act.action_type == "add_clip":
                aid = str(p.get("asset_id", ""))
                asset = candidate.get_asset(aid)
                if asset:
                    in_s = max(0.0, float(p.get("in_sec", 0.0)))
                    out_s = min(asset.duration_sec, max(in_s + 0.6, float(p.get("out_sec", min(asset.duration_sec, 3.0)))))
                    new_cid = f"clip_{len(candidate.timeline) + 1:02d}_{uuid.uuid4().hex[:3]}"
                    new_clip = TimelineClip(
                        clip_id=new_cid,
                        asset_id=asset.asset_id,
                        in_sec=round(in_s, 2),
                        out_sec=round(out_s, 2),
                        shot_scale=asset.shot_scale,
                        reason="手动或 AI 对话追加至主轨",
                    )
                    ins_idx = int(p.get("insert_index", -1))
                    if 0 <= ins_idx <= len(candidate.timeline):
                        candidate.timeline.insert(ins_idx, new_clip)
                    else:
                        candidate.timeline.append(new_clip)
                    applied.append(act.description or f"将素材「{asset.filename}」加入视频主轨")

            elif act.action_type == "set_speed":
                cid = p.get("clip_id", "ALL")
                spd = round(max(0.5, min(2.0, float(p.get("speed", 1.0)))), 2)
                touched = False
                for c in candidate.timeline:
                    if cid == "ALL" or c.clip_id == cid:
                        if c.locked:
                            warnings.append(f"片段 {c.clip_id} 已锁定，跳过变速。")
                            continue
                        c.speed = spd
                        touched = True
                if touched:
                    applied.append(act.description or f"调整倍速至 {spd}x")

            elif act.action_type == "trim_clip":
                cid = p.get("clip_id")
                for c in candidate.timeline:
                    if c.clip_id == cid:
                        if c.locked:
                            warnings.append(f"片段 {cid} 已锁定，跳过裁剪。")
                            break
                        asset = candidate.get_asset(c.asset_id)
                        max_d = asset.duration_sec if asset else c.out_sec
                        new_in = max(0.0, min(max_d - 0.4, float(p.get("in_sec", c.in_sec))))
                        new_out = min(max_d, max(new_in + 0.4, float(p.get("out_sec", c.out_sec))))
                        c.in_sec, c.out_sec = round(new_in, 2), round(new_out, 2)
                        if "beat_aligned" in p:
                            c.beat_aligned = bool(p["beat_aligned"])
                        applied.append(act.description or f"裁剪镜头 {cid} 为 [{c.in_sec}s, {c.out_sec}s]")
                        break

            elif act.action_type == "set_transition":
                cid = p.get("clip_id", "ALL")
                t_type = str(p.get("transition", "fade"))
                if t_type not in VALID_TRANSITIONS:
                    t_type = "fade"
                if t_type == "none":
                    t_type = "cut"
                t_dur = round(max(0.2, min(1.2, float(p.get("duration", 0.45)))), 2)
                touched = False
                for idx, c in enumerate(candidate.timeline):
                    if idx >= len(candidate.timeline) - 1:
                        c.transition = "cut"
                        continue
                    if cid == "ALL" or c.clip_id == cid:
                        c.transition = t_type
                        c.transition_duration = t_dur
                        touched = True
                if touched:
                    applied.append(act.description or f"设置镜头接缝转场为 {t_type}")

            elif act.action_type == "add_pip":
                aid = str(p.get("asset_id", ""))
                asset = candidate.get_asset(aid)
                if not asset and candidate.assets:
                    asset = next((a for a in candidate.assets if not a.excluded), candidate.assets[0])
                if asset:
                    t_start = round(max(0.0, float(p.get("timeline_start_sec", candidate.ui_state.playhead_sec))), 2)
                    in_s = round(max(0.0, float(p.get("in_sec", 0.0))), 2)
                    dur_s = float(p.get("duration_sec", 2.6))
                    out_s = round(min(asset.duration_sec, max(in_s + 0.5, float(p.get("out_sec", in_s + dur_s)))), 2)
                    t_end = round(t_start + (out_s - in_s), 2)

                    # 自动检测时间重叠并分配不冲突的子轨道 track_index + 避让已被占用的角落
                    overlapping = [
                        ep for ep in candidate.pip_clips
                        if not (ep.timeline_end_sec <= t_start + 0.05 or ep.timeline_start_sec >= t_end - 0.05)
                    ]
                    if "track_index" in p and p["track_index"] is not None:
                        track_idx = max(0, int(p["track_index"]))
                    else:
                        used_lanes = {ep.track_index for ep in overlapping}
                        track_idx = 0
                        while track_idx in used_lanes:
                            track_idx += 1

                    raw_pos = p.get("position")
                    if raw_pos and str(raw_pos) in VALID_PIP_POSITIONS:
                        pos = str(raw_pos)
                    else:
                        used_pos = {ep.position for ep in overlapping}
                        pos = next(
                            (cand_p for cand_p in ("top-right", "top-left", "bottom-right", "bottom-left", "center") if cand_p not in used_pos),
                            "top-right",
                        )

                    x_val = round(max(0.0, min(0.88, float(p["x"]))), 4) if p.get("x") is not None else None
                    y_val = round(max(0.0, min(0.88, float(p["y"]))), 4) if p.get("y") is not None else None
                    if x_val is not None and y_val is not None:
                        pos = "custom"
                    z_val = int(p["z_index"]) if p.get("z_index") is not None else (track_idx + 1)

                    scale = round(max(0.18, min(0.65, float(p.get("scale", 0.34)))), 2)
                    new_pip = PipClip(
                        pip_id=f"pip_{len(candidate.pip_clips) + 1:02d}_{uuid.uuid4().hex[:3]}",
                        asset_id=asset.asset_id,
                        timeline_start_sec=t_start,
                        in_sec=in_s,
                        out_sec=out_s,
                        position=pos,
                        scale=scale,
                        anchor_clip_id=str(p.get("anchor_clip_id", "")),
                        label=str(p.get("label", asset.filename)),
                        track_index=track_idx,
                        x=x_val,
                        y=y_val,
                        z_index=z_val,
                    )
                    candidate.pip_clips.append(new_pip)
                    applied.append(act.description or f"新增画中画 {new_pip.pip_id}（轨 {track_idx + 1} · {asset.filename}）")

            elif act.action_type == "update_pip":
                pid = str(p.get("pip_id", ""))
                pip = candidate.get_pip(pid)
                if pip and not pip.locked:
                    if "timeline_start_sec" in p:
                        pip.timeline_start_sec = round(max(0.0, float(p["timeline_start_sec"])), 2)
                    if "in_sec" in p or "out_sec" in p:
                        asset = candidate.get_asset(pip.asset_id)
                        max_d = asset.duration_sec if asset else pip.out_sec
                        pip.in_sec = round(max(0.0, float(p.get("in_sec", pip.in_sec))), 2)
                        pip.out_sec = round(min(max_d, max(pip.in_sec + 0.4, float(p.get("out_sec", pip.out_sec)))), 2)
                    if "position" in p and str(p["position"]) in VALID_PIP_POSITIONS:
                        pip.position = str(p["position"])
                        if pip.position != "custom":
                            pip.x = None
                            pip.y = None
                    if "x" in p and p["x"] is not None:
                        pip.x = round(max(0.0, min(0.88, float(p["x"]))), 4)
                        pip.position = "custom"
                    if "y" in p and p["y"] is not None:
                        pip.y = round(max(0.0, min(0.88, float(p["y"]))), 4)
                        pip.position = "custom"
                    if "track_index" in p and p["track_index"] is not None:
                        pip.track_index = max(0, int(p["track_index"]))
                    if "z_index" in p and p["z_index"] is not None:
                        pip.z_index = max(1, int(p["z_index"]))
                    if "scale" in p:
                        pip.scale = round(max(0.18, min(0.65, float(p["scale"]))), 2)
                    applied.append(act.description or f"更新画中画 {pid} 参数")

            elif act.action_type == "remove_pip":
                pid = str(p.get("pip_id", ""))
                pip = candidate.get_pip(pid)
                if pip:
                    if pip.locked:
                        warnings.append(f"画中画 {pid} 已锁定，跳过删除。")
                        continue
                    candidate.pip_clips = [x for x in candidate.pip_clips if x.pip_id != pid]
                    applied.append(act.description or f"删除画中画 {pid}")

            elif act.action_type == "update_subtitle":
                cid = p.get("clip_id")
                for c in candidate.timeline:
                    if c.clip_id == cid:
                        c.subtitle_text = str(p.get("subtitle_text", c.subtitle_text))
                        applied.append(act.description or f"更新 {cid} 字幕")
                        break

            elif act.action_type == "clear_subtitles":
                for c in candidate.timeline:
                    c.subtitle_text = ""
                candidate.subtitles = [s for s in candidate.subtitles if s.locked]
                candidate.subtitle_mode = "none"
                applied.append(act.description or "清空全部画面字幕")

            elif act.action_type == "add_subtitle_item":
                txt = str(p.get("text", "")).strip()
                if txt:
                    st = round(max(0.0, float(p.get("start_sec", candidate.ui_state.playhead_sec))), 2)
                    default_end = max(st + 2.5, min(candidate.total_duration_sec or (st + 3.0), st + 3.0))
                    ed = round(max(st + 0.4, float(p.get("end_sec", default_end))), 2)
                    overlapping = [
                        s for s in candidate.subtitles
                        if not (s.end_sec <= st + 0.05 or s.start_sec >= ed - 0.05)
                    ]
                    if p.get("track_index") is not None:
                        t_idx = max(0, int(p["track_index"]))
                    else:
                        used_lanes = {s.track_index for s in overlapping}
                        t_idx = 0
                        while t_idx in used_lanes:
                            t_idx += 1
                    raw_pos = p.get("position")
                    if raw_pos and str(raw_pos) in VALID_SUBTITLE_ITEM_POSITIONS:
                        pos = str(raw_pos)
                    else:
                        used_pos = {s.position for s in overlapping}
                        pos = "top" if "bottom" in used_pos else "bottom"
                    x_val = round(max(0.08, min(0.92, float(p["x"]))), 4) if p.get("x") is not None else None
                    y_val = round(max(0.06, min(0.94, float(p["y"]))), 4) if p.get("y") is not None else None
                    if x_val is not None and y_val is not None:
                        pos = "custom"
                    new_sub = SubtitleItem(
                        sub_id=f"sub_{len(candidate.subtitles) + 1:02d}_{uuid.uuid4().hex[:3]}",
                        text=txt,
                        start_sec=st,
                        end_sec=ed,
                        track_index=t_idx,
                        position=pos,
                        x=x_val,
                        y=y_val,
                        style_preset=str(p.get("style_preset", "")),
                        font_size=str(p.get("font_size", "")),
                        anchor_clip_id=str(p.get("anchor_clip_id", "")),
                    )
                    candidate.subtitles.append(new_sub)
                    applied.append(act.description or f"新增独立字幕 {new_sub.sub_id}（轨 {t_idx + 1}）")

            elif act.action_type == "update_subtitle_item":
                sid = str(p.get("sub_id", ""))
                sub = candidate.get_subtitle(sid)
                if sub and not sub.locked:
                    if "text" in p:
                        sub.text = str(p["text"]).strip()
                    if "start_sec" in p:
                        sub.start_sec = round(max(0.0, float(p["start_sec"])), 2)
                    if "end_sec" in p:
                        sub.end_sec = round(max(sub.start_sec + 0.4, float(p["end_sec"])), 2)
                    if "position" in p and str(p["position"]) in VALID_SUBTITLE_ITEM_POSITIONS:
                        sub.position = str(p["position"])
                        if sub.position != "custom":
                            sub.x = None
                            sub.y = None
                    if "x" in p and p["x"] is not None:
                        sub.x = round(max(0.08, min(0.92, float(p["x"]))), 4)
                        sub.position = "custom"
                    if "y" in p and p["y"] is not None:
                        sub.y = round(max(0.06, min(0.94, float(p["y"]))), 4)
                        sub.position = "custom"
                    if "track_index" in p and p["track_index"] is not None:
                        sub.track_index = max(0, int(p["track_index"]))
                    if "style_preset" in p:
                        sub.style_preset = str(p["style_preset"])
                    if "font_size" in p:
                        sub.font_size = str(p["font_size"])
                    applied.append(act.description or f"更新独立字幕 {sid}")

            elif act.action_type == "remove_subtitle_item":
                sid = str(p.get("sub_id", ""))
                sub = candidate.get_subtitle(sid)
                if sub:
                    if sub.locked:
                        warnings.append(f"独立字幕 {sid} 已锁定，跳过删除。")
                        continue
                    candidate.subtitles = [s for s in candidate.subtitles if s.sub_id != sid]
                    applied.append(act.description or f"删除独立字幕 {sid}")

            elif act.action_type == "update_fact":
                fid = p.get("fact_id")
                new_val = str(p.get("new_value", "")).strip()
                for f in candidate.fact_checks:
                    if f.fact_id == fid and new_val:
                        old_val = f.final_value
                        f.user_override = new_val
                        f.confirmed = True
                        old_num = re.sub(r"[^\d.]", "", old_val)
                        for c in candidate.timeline:
                            if old_val and old_val in c.subtitle_text:
                                c.subtitle_text = c.subtitle_text.replace(old_val, new_val)
                            elif f.category == "price" and old_num:
                                c.subtitle_text = re.sub(rf"{re.escape(old_num)}\s*(?:元|块|块钱)", new_val, c.subtitle_text)
                        for s in candidate.subtitles:
                            if old_val and old_val in s.text:
                                s.text = s.text.replace(old_val, new_val)
                            elif f.category == "price" and old_num:
                                s.text = re.sub(rf"{re.escape(old_num)}\s*(?:元|块|块钱)", new_val, s.text)
                        applied.append(act.description or f"确认事实核对项 {f.label} 为 {new_val}")
                        break

            elif act.action_type == "reorder_clips":
                order = list(p.get("clip_ids", []))
                cmap = {c.clip_id: c for c in candidate.timeline}
                reordered = [cmap[cid] for cid in order if cid in cmap]
                rest = [c for c in candidate.timeline if c.clip_id not in order]
                if reordered:
                    candidate.timeline = reordered + rest
                    applied.append(act.description or "调整主轨镜头排列顺序")

            elif act.action_type == "toggle_lock":
                cid = p.get("clip_id")
                pip_id = p.get("pip_id")
                if pip_id:
                    pip = candidate.get_pip(str(pip_id))
                    if pip:
                        pip.locked = bool(p.get("locked", not pip.locked))
                        applied.append(act.description or f"切换画中画 {pip_id} 锁定状态")
                else:
                    for c in candidate.timeline:
                        if c.clip_id == cid:
                            c.locked = bool(p.get("locked", not c.locked))
                            applied.append(act.description or f"切换镜头 {cid} 锁定状态")
                            break

            elif act.action_type == "replace_clip_asset":
                cid = p.get("clip_id")
                new_asset = candidate.get_asset(str(p.get("asset_id", "")))
                if new_asset:
                    for c in candidate.timeline:
                        if c.clip_id == cid and not c.locked:
                            c.asset_id = new_asset.asset_id
                            c.in_sec = 0.0
                            c.out_sec = round(min(new_asset.duration_sec, 3.5), 2)
                            c.shot_scale = new_asset.shot_scale
                            applied.append(act.description or f"替换 {cid} 源素材为 {new_asset.filename}")
                            break

            elif act.action_type == "update_project_settings":
                if "aspect_ratio" in p and p["aspect_ratio"] in ("9:16", "16:9", "1:1"):
                    candidate.aspect_ratio = str(p["aspect_ratio"])
                if "target_duration_sec" in p:
                    candidate.target_duration_sec = max(5.0, min(120.0, float(p["target_duration_sec"])))
                if "keep_original_audio" in p:
                    candidate.keep_original_audio = bool(p["keep_original_audio"])
                if "bgm_ducking" in p:
                    candidate.bgm_ducking = bool(p["bgm_ducking"])
                if "bgm_volume" in p:
                    candidate.bgm_volume = max(0.0, min(1.0, float(p["bgm_volume"])))
                if "beat_times_sec" in p and isinstance(p["beat_times_sec"], list):
                    candidate.beat_times_sec = [round(float(x), 3) for x in p["beat_times_sec"] if isinstance(x, (int, float))]
                if "subtitle_style" in p and isinstance(p["subtitle_style"], dict):
                    cur_ss = {**DEFAULT_SUBTITLE_STYLE, **(candidate.subtitle_style or {})}
                    sp = p["subtitle_style"]
                    if sp.get("preset") in VALID_SUBTITLE_STYLES:
                        cur_ss["preset"] = sp["preset"]
                    if sp.get("font_size") in VALID_SUBTITLE_SIZES:
                        cur_ss["font_size"] = sp["font_size"]
                    if sp.get("position") in VALID_SUBTITLE_POSITIONS:
                        cur_ss["position"] = sp["position"]
                    if "visible" in sp:
                        cur_ss["visible"] = bool(sp["visible"])
                    candidate.subtitle_style = cur_ss
                applied.append(act.description or "更新工程导出与音频设置")

            elif act.action_type == "apply_style_preset":
                touched = False
                cid = str(p.get("clip_id", "ALL") or "ALL")
                if "color_preset" in p:
                    preset = str(p["color_preset"]).strip()
                    if preset in VALID_COLOR_PRESETS:
                        if cid == "ALL":
                            candidate.color_preset = preset
                            for c in candidate.timeline:
                                if not c.locked:
                                    c.color_preset = ""
                            touched = True
                        else:
                            for c in candidate.timeline:
                                if c.clip_id == cid:
                                    if c.locked:
                                        warnings.append(f"片段 {cid} 已锁定，跳过单镜调色。")
                                    else:
                                        c.color_preset = "" if preset == "none" else preset
                                        touched = True
                                    break
                if "j_cut_sec" in p:
                    candidate.j_cut_sec = round(max(0.0, min(0.8, float(p["j_cut_sec"]))), 2)
                    touched = True
                if touched:
                    applied.append(act.description or f"应用画面风格预设（{candidate.color_preset} / J-Cut {candidate.j_cut_sec}s）")

            elif act.action_type == "set_camera_motion":
                cid = str(p.get("clip_id", "ALL") or "ALL")
                motion = str(p.get("camera_motion", "none")).strip()
                if motion not in VALID_CAMERA_MOTIONS:
                    warnings.append(f"不支持的运镜类型：{motion}")
                    continue
                touched = False
                for c in candidate.timeline:
                    if cid == "ALL" or c.clip_id == cid:
                        if c.locked:
                            warnings.append(f"片段 {c.clip_id} 已锁定，跳过运镜修改。")
                            continue
                        c.camera_motion = motion
                        touched = True
                if touched:
                    applied.append(act.description or f"设置运镜效果为 {motion}")

        if not applied:
            return self.current, [], warnings

        # 自动执行跨轨依赖完整性收敛
        cascade_notes = enforce_post_mutation_integrity(candidate)

        if candidate.timeline:
            errors = validate_edl(candidate)
            if errors:
                warnings.extend([f"校验未通过，已回绝修改：{e}" for e in errors])
                return self.current, [], warnings

        next_v = max(self._snapshots.keys()) + 1
        candidate.version = next_v
        candidate.bump_revision()
        candidate.edit_history.append(
            {
                "version": next_v,
                "parent_version": self._current_version,
                "state_revision": candidate.state_revision,
                "instruction": instruction,
                "applied_actions": applied,
                "cascade_notes": cascade_notes,
            }
        )
        self._snapshots[next_v] = copy.deepcopy(candidate)
        self._current_version = next_v
        return self.current, applied, warnings

    def rollback(self, target_version: int, current_revision: int | None = None) -> EDLProject:
        """无损回滚到指定历史版本，同时确保 state_revision 单调递增（通知前端与 AI 快照已翻新）。"""
        if target_version not in self._snapshots:
            raise KeyError(f"无法回滚：版本 v{target_version} 不存在")
        prev_rev = max(current_revision or 0, self.current.state_revision)
        self._current_version = target_version
        self._snapshots[target_version].state_revision = prev_rev + 1
        return self.current

    def diff_versions(self, v_a: int, v_b: int) -> dict[str, Any]:
        pa, pb = self.get_version(v_a), self.get_version(v_b)
        ids_a = [c.clip_id for c in pa.timeline]
        ids_b = [c.clip_id for c in pb.timeline]
        return {
            "from_version": v_a,
            "to_version": v_b,
            "duration_before": pa.total_duration_sec,
            "duration_after": pb.total_duration_sec,
            "pip_count_before": len(pa.pip_clips),
            "pip_count_after": len(pb.pip_clips),
            "removed_clips": [cid for cid in ids_a if cid not in ids_b],
            "remaining_clips": ids_b,
        }
