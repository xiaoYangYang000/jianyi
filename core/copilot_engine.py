from __future__ import annotations

import json
import re
from dataclasses import asdict
from typing import Any

from core.ai_client import AIConfig, chat_json
from core.context_builder import build_10d_project_context
from core.dependency_checker import analyze_action_dependencies
from core.edl_manager import EDLVersionManager, parse_nl_edit_actions
from core.memory_manager import ProjectMemory, UserPreferences
from core.models import EDLProject, EditAction, SUPPORTED_EDIT_ACTIONS
from core.multimodal_index import run_on_demand_l3_vlm, search_multimodal_index
from core.sequence_optimizer import build_director_cut_edl
from core.shot_planner import detect_missing_shots


def _is_qa_query(text: str) -> bool:
    t = text.strip()
    qa_patterns = (
        "哪些", "哪几", "哪个", "哪段", "找出", "找一下", "推荐", "最适合",
        "缺什么", "缺少什么", "画质最低", "画质最高", "最好", "为什么", "分析一下", "看看素材",
    )
    edit_verbs = ("剪成", "重剪", "缩短", "加快", "删掉", "删除", "移到", "放到", "改成", "加上", "添加", "清空", "锁定")
    if any(k in t for k in qa_patterns) and not any(v in t for v in edit_verbs):
        return True
    if t.endswith(("?", "？")) and not any(v in t for v in edit_verbs):
        return True
    return False


def _is_full_cut_request(project: EDLProject, text: str) -> bool:
    t = text.strip()
    if not project.timeline and project.assets and not _is_qa_query(t):
        return True
    full_keywords = ("剪成", "重新剪", "重剪", "重新编排", "从头剪", "一键粗剪", "全部素材", "交叉剪辑", "混剪")
    return any(k in t for k in full_keywords)


def answer_project_qa(
    project: EDLProject,
    multimodal_index: dict[str, Any],
    context_10d: dict[str, Any],
    user_message: str,
    ai_config: AIConfig | None,
) -> tuple[str, bool]:
    """
    [理解层 & L3 按需深度理解] 回答用户关于素材检索、开场选片推荐、拍摄缺口、画质诊断的提问，不修改时间轴。
    返回 (回答文本, 是否触发了 L3 视觉缓存更新)。
    """
    candidates = search_multimodal_index(multimodal_index, user_message, top_k=3)
    l3_updated = False

    # 若问题涉及画面构图、光线、人物细节或“最适合做开场”，仅对 Top-2 候选素材按需触发 L3 深度理解
    needs_l3 = any(k in user_message for k in ("开场", "光线", "构图", "人物", "细节", "精彩", "高光", "笑", "动作"))
    if needs_l3:
        for cand in candidates[:2]:
            asset = project.get_asset(cand["asset_id"])
            if asset and not asset.deep_visual_notes:
                note = run_on_demand_l3_vlm(asset, user_message, ai_config)
                if note:
                    cand["l3_deep"]["deep_visual_notes"] = note
                    l3_updated = True

    gaps = detect_missing_shots(project.assets, project.shot_plan).get("suggestions", [])

    if ai_config and ai_config.is_chat_ready:
        sys_prompt = (
            "你是简忆（JianYi）AI 导演剪辑副驾驶。请基于 10 维工程上下文与多模态索引，用简洁专业、有条理的中文回答用户的剪辑咨询。\n"
            "要求：明确点出具体的素材名称/编号（如 asset_01）或时间轴镜头编号（如 clip_02）、画质分或时间区间，控制在 180 字以内。"
            '返回 JSON：{"reply":"你的专业回答"}。'
        )
        payload = {
            "question": user_message,
            "top_matched_assets": candidates,
            "shot_gaps": gaps,
            "timeline_summary": context_10d.get("03_timeline_structure"),
            "ui_state": context_10d.get("08_current_ui_state"),
        }
        res = chat_json(ai_config, sys_prompt, json.dumps(payload, ensure_ascii=False))
        if res and res.get("reply"):
            return str(res["reply"]), l3_updated

    # 离线确定性高可读回答兜底
    if "缺" in user_message and gaps:
        return "根据当前素材库与拍摄策划对比：\n" + "\n".join(f"• {g}" for g in gaps[:3]), l3_updated

    if not candidates:
        return "当前工程还没有导入可用视频素材，可以先在左上角素材面板导入实拍视频，我会自动在后台建立多模态索引。", l3_updated

    lines = ["基于当前多模态素材索引与三维画质评分，为你筛选出最匹配的镜头："]
    for idx, c in enumerate(candidates, start=1):
        l2 = c["l2_content"]
        deep = c["l3_deep"].get("deep_visual_notes") or l2.get("scene_summary") or f"{l2['shot_scale']}画面"
        lines.append(
            f"{idx}. 「{c['name']}」（{c['asset_id']} · 画质 {l2['quality_score']} · {l2['shot_scale']}）：{deep}"
        )
    return "\n".join(lines), l3_updated


def plan_copilot_edit(
    project: EDLProject,
    context_10d: dict[str, Any],
    user_message: str,
    ai_config: AIConfig | None,
) -> tuple[str, list[EditAction]]:
    """
    [决策层] 结合 10 维工程上下文、多轮对话历史与双层记忆，生成受约束的 EditAction 方案与导演回复说明。
    """
    if ai_config and ai_config.is_chat_ready:
        sys_prompt = (
            "你是简忆（JianYi）AI 导演副驾驶。请根据 10 维工程上下文（特别注意 08_current_ui_state 里的选中对象/播放头位置、"
            "09_history_and_memory 里的对话上下文与项目风格约束、10_engineering_constraints 里的锁定镜头），"
            "将用户需求编译为受约束的结构化操作列表 JSON：\n"
            '{"reply":"简短告诉用户你做了/建议做什么修改（60字内）","actions":[{"action_type":"...","description":"清晰中文步骤说明","params":{...}}]}。\n'
            "白名单 action_type 与参数规范：\n"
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
            "严禁编造不存在的 clip_id / asset_id / pip_id！"
        )
        payload = {"user_message": user_message, "project_context_10d": context_10d}
        res = chat_json(ai_config, sys_prompt, json.dumps(payload, ensure_ascii=False))
        if res and isinstance(res.get("actions"), list):
            acts: list[EditAction] = []
            for raw in res["actions"]:
                atype = str(raw.get("action_type", ""))
                if atype in SUPPORTED_EDIT_ACTIONS:
                    acts.append(
                        EditAction.create(
                            atype,
                            str(raw.get("description", atype)),
                            dict(raw.get("params", {})),
                        )
                    )
            if acts:
                analyze_action_dependencies(project, acts)
                return str(res.get("reply") or f"已为你规划 {len(acts)} 项时间轴修改。"), acts

    # 离线确定性规则引擎兜底
    acts = parse_nl_edit_actions(project, user_message, ai_config=None)
    if acts:
        summary_str = "；".join(a.description for a in acts[:3])
        return f"已按你的意图完成解析：{summary_str}。", acts

    return (
        "我已读取当前时间轴状态，但刚才这句话没有匹配到具体修改动作。你可以直接说：‘把这个片段缩短到 2 秒’、‘全片加上柔和叠化转场’、‘在这里加个右上角画中画’或‘把全部素材重剪成 20 秒高燃短片’。",
        [],
    )


def regenerate_single_action_item(
    project: EDLProject,
    context_10d: dict[str, Any],
    original_action: dict[str, Any],
    user_hint: str,
    ai_config: AIConfig | None,
) -> EditAction:
    """
    [机制 B：单项重生成] 用户在多步修改方案卡片中对其中某 1 条建议不满意时，仅针对该条重新生成替代参数或动作，不动其余条目。
    """
    atype = str(original_action.get("action_type", "set_speed"))
    params = dict(original_action.get("params", {}))

    if ai_config and ai_config.is_chat_ready:
        sys_prompt = (
            "用户希望重新调整剪辑方案中的某一条单步操作（生成不同的替代参数或更优方案）。\n"
            '请返回单条动作 JSON：{"action_type":"...","description":"新的中文说明","params":{...}}。'
            f"允许的 action_type：{sorted(SUPPORTED_EDIT_ACTIONS)}。严禁使用不存在的 ID。"
        )
        payload = {
            "rejected_action": original_action,
            "user_hint": user_hint or "换一种更自然的参数或处理方式",
            "timeline": context_10d.get("03_timeline_structure"),
            "assets": context_10d.get("01_assets_library"),
        }
        res = chat_json(ai_config, sys_prompt, json.dumps(payload, ensure_ascii=False), temperature=0.7)
        if res and str(res.get("action_type", "")) in SUPPORTED_EDIT_ACTIONS:
            new_act = EditAction.create(
                str(res["action_type"]),
                str(res.get("description", "重新生成的调整建议")),
                dict(res.get("params", {})),
            )
            analyze_action_dependencies(project, [new_act])
            return new_act

    # 离线智能换参兜底
    if atype == "set_speed":
        cur_s = float(params.get("speed", 1.25))
        alt_s = 1.15 if cur_s >= 1.25 else 1.35
        params["speed"] = alt_s
        desc = f"（重生成）将 {params.get('clip_id', '片段')} 倍速微调为更柔和的 {alt_s}x"
    elif atype == "trim_clip":
        in_s = float(params.get("in_sec", 0.0))
        out_s = float(params.get("out_sec", 2.5))
        alt_out = round(max(in_s + 1.0, out_s - 0.5), 2)
        params["out_sec"] = alt_out
        desc = f"（重生成）将 {params.get('clip_id', '片段')} 裁剪区间调整为 [{in_s}s, {alt_out}s]"
    elif atype == "set_transition":
        cur_t = str(params.get("transition", "fade"))
        alt_t = "fadeblack" if cur_t == "fade" else "fade"
        params["transition"] = alt_t
        desc = f"（重生成）改用「{'闪黑过渡' if alt_t == 'fadeblack' else '柔和叠化'}」转场"
    elif atype == "apply_style_preset":
        cur_s = str(params.get("color_preset", "cinematic_teal"))
        alt_s = "film_warm" if cur_s == "cinematic_teal" else "cinematic_teal"
        params["color_preset"] = alt_s
        desc = f"（重生成）切换画面风格预设为「{alt_s}」"
    elif atype == "set_camera_motion":
        cur_m = str(params.get("camera_motion", "zoom_in_slow"))
        alt_m = "zoom_out_slow" if cur_m == "zoom_in_slow" else "zoom_in_slow"
        params["camera_motion"] = alt_m
        desc = f"（重生成）将 {params.get('clip_id', '片段')} 运镜替换为 {alt_m}"
    else:
        desc = f"（重生成）{original_action.get('description', atype)}"

    new_act = EditAction.create(atype, desc, params)
    analyze_action_dependencies(project, [new_act])
    return new_act


def serialize_actions(actions: list[EditAction]) -> list[dict[str, Any]]:
    return [asdict(a) for a in actions]
