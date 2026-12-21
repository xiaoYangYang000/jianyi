from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, HTTPException

from backend.schemas import (
    CopilotApplyPartialReq,
    CopilotChatReq,
    CopilotRegenItemReq,
    ProjectMemoryUpdateReq,
    UIStateSyncReq,
    UserPreferencesUpdateReq,
    ok_response,
)
from backend.storage import (
    ProjectStore,
    load_ai_config,
    load_global_preferences,
    save_global_preferences,
    serialize_project_for_client,
)
from backend.routers.adapters import ingest_adapter_video_artifacts
from core.adapters import AdapterInput, default_adapter_registry
from core.ai_client import consume_token_usage
from core.context_builder import build_10d_project_context
from core.copilot_engine import (
    _is_full_cut_request,
    _is_qa_query,
    answer_project_qa,
    plan_copilot_edit,
    regenerate_single_action_item,
    serialize_actions,
)
from core.edl_manager import validate_edl
from core.models import EditAction
from core.sequence_optimizer import build_director_cut_edl

router = APIRouter(tags=["JianYi AI Copilot (4-Layer Engine)"])


def _route_adapter_for_message(text: str) -> str:
    """两阶段轻量路由：仅当用户明确命中 6 大专业适配器意图时按需召回，0 额外 Token。"""
    t = text.strip()
    if any(k in t for k in ("手绘片头", "手绘章节", "涂鸦片头", "涂鸦卡", "手账片头")):
        return "art_expression.anidoodle"
    if any(k in t for k in ("动态花字", "动态标题", "矢量标题", "影院标题")):
        return "motion_effect.vibemotion"
    if any(k in t for k in ("连贯性体检", "连贯体检", "呆板镜头", "防呆板", "PPT感", "质量体检")):
        return "smart_editing.onetake"
    if any(k in t for k in ("卡点", "踩点", "鼓点", "音乐节奏")):
        return "audio_rhythm.pdoom"
    if any(k in t for k in ("镜头语言", "镜头配方", "分镜配方", "运镜配方")):
        return "shot_language.shotcraft"
    return ""


def _apply_inline_ui_state(proj: Any, ui_req: UIStateSyncReq) -> bool:
    changed = False
    if ui_req.playhead_sec is not None:
        proj.ui_state.playhead_sec = round(max(0.0, float(ui_req.playhead_sec)), 2)
        changed = True
    if ui_req.selected_type is not None:
        proj.ui_state.selected_type = str(ui_req.selected_type)
        changed = True
    if ui_req.selected_id is not None:
        proj.ui_state.selected_id = str(ui_req.selected_id)
        changed = True
    if ui_req.active_track is not None:
        proj.ui_state.active_track = str(ui_req.active_track)
        changed = True
    if ui_req.active_tool is not None:
        proj.ui_state.active_tool = str(ui_req.active_tool)
        changed = True
    if ui_req.manual_op_note:
        ops = list(proj.ui_state.recent_manual_ops)
        ops.append(ui_req.manual_op_note)
        proj.ui_state.recent_manual_ops = ops[-8:]
        changed = True
    return changed


@router.post("/projects/{pid}/ui-state")
def sync_ui_state(pid: str, req: UIStateSyncReq) -> dict[str, Any]:
    """
    [状态 1：实时同步 · 0 Token]
    前端工作台选中片段、移动播放头、切换轨道或完成手动微操作时轻量同步状态，不触发任何大模型调用。
    """
    try:
        store = ProjectStore(pid)
        proj, meta = store.load_project_and_meta()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if _apply_inline_ui_state(proj, req):
        store.save_project(proj, meta=meta, save_version_snapshot=False, refresh_index=False)

    return ok_response(
        {
            "state_revision": proj.state_revision,
            "ai_perception_state": proj.ai_perception_state,
            "ui_state": proj.to_dict()["ui_state"],
        }
    )


@router.get("/projects/{pid}/context")
def get_project_10d_context(pid: str) -> dict[str, Any]:
    """获取当前工程的 10 维统一上下文快照与多模态索引摘要。"""
    try:
        store = ProjectStore(pid)
        proj, meta = store.load_project_and_meta()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    mm_idx = store.load_multimodal_index(proj)
    mem = store.load_memory()
    prefs = load_global_preferences()
    ctx = build_10d_project_context(proj, mm_idx, mem, prefs, extra_meta=meta)
    return ok_response(
        {
            "state_revision": proj.state_revision,
            "ai_perception_state": proj.ai_perception_state,
            "index_summary": mm_idx.get("summary", {}),
            "context_10d": ctx,
        }
    )


@router.get("/projects/{pid}/copilot/history")
def get_copilot_history(pid: str) -> dict[str, Any]:
    try:
        store = ProjectStore(pid)
        proj, _ = store.load_project_and_meta()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    mem = store.load_memory()
    return ok_response(
        {
            "state_revision": proj.state_revision,
            "ai_perception_state": proj.ai_perception_state,
            "messages": mem.chat_messages,
            "project_memory": {
                "style_constraints": mem.style_constraints,
                "pacing_note": mem.pacing_note,
                "transition_note": mem.transition_note,
                "subtitle_note": mem.subtitle_note,
            },
        }
    )


@router.post("/projects/{pid}/copilot/chat")
def copilot_chat(pid: str, req: CopilotChatReq) -> dict[str, Any]:
    """
    [状态 3：深度推理 · 四层 Copilot 主入口]
    1. 同步前端实时 ui_state，提取项目级风格约束写入 ProjectMemory；
    2. 构建 10 维 ProjectContextSnapshot + 多模态索引；
    3. 自动路由：QA 检索问答（含按需 L3 VLM 精读） / 全片导演重排 / 结构化 EditAction 局部微调；
    4. 执行前校验 base_revision 乐观锁：若思考期间用户手动改了时间轴，自动拦截过期执行并转为待确认方案卡片；
    5. 单步指令直接执行并附带一键撤回快照；多步复合方案（>=3 项或 propose 模式）输出局部采纳卡片。
    """
    try:
        store = ProjectStore(pid)
        proj, meta = store.load_project_and_meta()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    t0 = time.perf_counter()
    if req.ui_state is not None:
        _apply_inline_ui_state(proj, req.ui_state)
        store.save_project(proj, meta=meta, save_version_snapshot=False, refresh_index=False)

    mem = store.load_memory()
    prefs = load_global_preferences()
    ai_cfg = load_ai_config()

    user_msg_text = req.message.strip()
    mem.append_message("user", user_msg_text, intent="user_input", mode="user", state_revision=proj.state_revision)
    mem.extract_project_constraint_from_text(user_msg_text)

    mm_idx = store.load_multimodal_index(proj)
    ctx_10d = build_10d_project_context(proj, mm_idx, mem, prefs, extra_meta=meta)

    # ---------- 分支 A：纯问答与素材检索（不改时间轴，按需触发 L3 深度视觉理解） ----------
    if _is_qa_query(user_msg_text):
        reply_txt, l3_updated = answer_project_qa(proj, mm_idx, ctx_10d, user_msg_text, ai_cfg)
        if l3_updated:
            store.save_project(proj, meta=meta, save_version_snapshot=False, refresh_index=True)
        ai_msg = mem.append_message(
            "assistant",
            reply_txt,
            intent="qa",
            mode="qa",
            state_revision=proj.state_revision,
        )
        store.save_memory(mem)
        tracker = store.load_metrics()
        tracker.record_stage("copilot_qa", round(time.perf_counter() - t0, 3))
        tracker.record_tokens("copilot_qa", consume_token_usage())
        store.save_metrics(tracker)
        return ok_response(
            {
                "message": ai_msg,
                "edl": serialize_project_for_client(proj, meta),
                "state_revision": proj.state_revision,
            }
        )

    # ---------- 分支 A2：两阶段按需路由第三方能力适配器（卡点 / 镜头配方 / 连贯体检 / 动态花字 / 手绘片头） ----------
    matched_adapter_id = _route_adapter_for_message(user_msg_text)
    if matched_adapter_id:
        ad_params: dict[str, Any] = {}
        if matched_adapter_id == "audio_rhythm.pdoom" and meta.get("bgm_path"):
            ad_params["bgm_path"] = meta["bgm_path"]
        temp_dir = store.dir / "adapter_artifacts"
        temp_dir.mkdir(parents=True, exist_ok=True)
        ad_out = default_adapter_registry.invoke(
            matched_adapter_id,
            AdapterInput(
                project_id=pid,
                state_revision=proj.state_revision,
                context_10d=ctx_10d,
                user_intent=user_msg_text,
                params=ad_params,
                workspace_temp_dir=str(temp_dir),
            ),
        )
        ingested_acts = ingest_adapter_video_artifacts(store, proj, meta, ad_out)
        ad_actions = [EditAction(**a) for a in ad_out.proposed_actions] + ingested_acts
        if not ad_actions:
            ai_msg = mem.append_message(
                "assistant",
                ad_out.summary,
                intent="adapter",
                mode="qa",
                state_revision=proj.state_revision,
            )
            store.save_memory(mem)
            return ok_response(
                {
                    "message": ai_msg,
                    "edl": serialize_project_for_client(proj, meta),
                    "state_revision": proj.state_revision,
                }
            )

        # 复用统一执行引擎（单/双步直执 + 撤回；多步或 propose 模式走机制 B 局部采纳卡片）
        latest_proj, latest_meta = store.load_project_and_meta()
        need_card = req.execution_mode == "propose" or len(ad_actions) >= 3
        if need_card:
            ai_msg = mem.append_message(
                "assistant",
                ad_out.summary + "（可勾选局部采纳、微调参数或单项重生成）",
                intent="adapter",
                mode="proposal",
                actions=serialize_actions(ad_actions),
                state_revision=latest_proj.state_revision,
            )
            store.save_memory(mem)
            return ok_response(
                {
                    "message": ai_msg,
                    "edl": serialize_project_for_client(latest_proj, latest_meta),
                    "state_revision": latest_proj.state_revision,
                }
            )
        mgr = store.load_version_manager()
        ver_before = mgr.current.version
        updated_edl, applied, warnings = mgr.apply_actions(ad_actions, instruction=user_msg_text)
        if applied:
            store.save_project(updated_edl, meta=latest_meta, save_version_snapshot=True)
            cascades = updated_edl.edit_history[-1].get("cascade_notes", []) if updated_edl.edit_history else []
            ai_msg = mem.append_message(
                "assistant",
                ad_out.summary,
                intent="adapter",
                mode="executed",
                actions=serialize_actions(ad_actions),
                applied_summaries=applied,
                cascade_notes=cascades,
                warnings=warnings,
                version_before=ver_before,
                version_after=updated_edl.version,
                state_revision=updated_edl.state_revision,
            )
            store.save_memory(mem)
            return ok_response(
                {
                    "message": ai_msg,
                    "edl": serialize_project_for_client(updated_edl, latest_meta),
                    "state_revision": updated_edl.state_revision,
                }
            )

    # ---------- 分支 B：从零起片 / 全素材交叉重排 ----------
    if _is_full_cut_request(proj, user_msg_text):
        if not proj.assets:
            ai_msg = mem.append_message(
                "assistant",
                "当前工程尚未导入视频素材，请先在左上角「素材」面板上传视频，我再为你自动交叉排片。",
                intent="full_cut",
                mode="qa",
                state_revision=proj.state_revision,
            )
            store.save_memory(mem)
            return ok_response({"message": ai_msg, "edl": serialize_project_for_client(proj, meta), "state_revision": proj.state_revision})

        # 重新加载一次磁盘最新状态以执行乐观锁 CAS 检查
        latest_proj, latest_meta = store.load_project_and_meta()
        if req.base_revision is not None and req.base_revision != latest_proj.state_revision:
            ai_msg = mem.append_message(
                "assistant",
                f"⚠️ 检测到你在 AI 规划期间手动调整了工作台（版本 #{req.base_revision} → #{latest_proj.state_revision}），为避免覆盖你的最新修改，已暂停全片重排，请确认后重试。",
                intent="full_cut",
                mode="conflict",
                state_revision=latest_proj.state_revision,
            )
            store.save_memory(mem)
            return ok_response({"message": ai_msg, "edl": serialize_project_for_client(latest_proj, latest_meta), "state_revision": latest_proj.state_revision})

        mgr = store.load_version_manager()
        ver_before = latest_proj.version if latest_proj.timeline else None

        sub_mode = latest_proj.subtitle_mode
        if "无字幕" in user_msg_text or "不要字幕" in user_msg_text:
            sub_mode = "none"
        elif any(k in user_msg_text for k in ("短句", "金句", "氛围字幕", "配字幕")):
            sub_mode = "poetic"

        dur_m = None
        import re as _re
        m_d = _re.search(r"(\d+(?:\.\d+)?)\s*秒", user_msg_text)
        if m_d:
            dur_m = max(6.0, min(90.0, float(m_d.group(1))))

        new_edl = build_director_cut_edl(
            title=latest_proj.title,
            theme=latest_proj.theme,
            assets=latest_proj.assets,
            director_prompt=user_msg_text,
            subtitle_mode=sub_mode,
            segments=latest_proj.narrative_segments,
            fact_checks=latest_proj.fact_checks,
            target_duration_sec=dur_m or latest_proj.target_duration_sec,
            aspect_ratio=latest_proj.aspect_ratio,
            ai_config=ai_cfg,
            project_id=latest_proj.project_id,
        )
        new_edl.shot_plan = latest_proj.shot_plan
        new_edl.ui_state = latest_proj.ui_state
        new_edl.pip_clips = latest_proj.pip_clips
        next_v = (max(mgr.versions) + 1) if (mgr.versions and latest_proj.timeline) else 1
        new_edl.version = next_v
        new_edl.state_revision = latest_proj.state_revision + 1
        new_edl.edit_history = list(latest_proj.edit_history) + [
            {
                "version": next_v,
                "parent_version": ver_before or 0,
                "state_revision": new_edl.state_revision,
                "instruction": user_msg_text,
                "applied_actions": [f"全素材四段式交叉排片（共 {len(new_edl.timeline)} 个镜头，总长 {new_edl.total_duration_sec}s）"],
                "cascade_notes": [],
            }
        ]
        errs = validate_edl(new_edl)
        if errs:
            raise HTTPException(status_code=400, detail="；".join(errs))

        store.save_project(new_edl, meta=latest_meta, save_version_snapshot=True)
        ai_msg = mem.append_message(
            "assistant",
            f"已为你完成全素材四段式交叉排片！共生成 {len(new_edl.timeline)} 个节奏镜头（总时长 {new_edl.total_duration_sec}s），下方多轨时间轴已实时更新。",
            intent="full_cut",
            mode="executed",
            applied_summaries=[f"编排 {len(new_edl.timeline)} 个子镜头交叉穿插（覆盖全部有效素材）"],
            version_before=ver_before,
            version_after=new_edl.version,
            state_revision=new_edl.state_revision,
        )
        store.save_memory(mem)
        tracker = store.load_metrics()
        tracker.record_stage("copilot_full_cut", round(time.perf_counter() - t0, 3))
        tracker.record_tokens("copilot_full_cut", consume_token_usage())
        store.save_metrics(tracker)
        return ok_response(
            {
                "message": ai_msg,
                "edl": serialize_project_for_client(new_edl, latest_meta),
                "state_revision": new_edl.state_revision,
            }
        )

    # ---------- 分支 C：结构化 EditAction 局部微调（支持单步直接执行 & 多步局部采纳 & 乐观锁防覆盖） ----------
    reply_txt, actions = plan_copilot_edit(proj, ctx_10d, user_msg_text, ai_cfg)
    tracker = store.load_metrics()
    tracker.record_stage("copilot_edit", round(time.perf_counter() - t0, 3))
    tracker.record_tokens("copilot_edit", consume_token_usage())
    store.save_metrics(tracker)

    if not actions:
        ai_msg = mem.append_message(
            "assistant",
            reply_txt,
            intent="edit",
            mode="qa",
            state_revision=proj.state_revision,
        )
        store.save_memory(mem)
        return ok_response({"message": ai_msg, "edl": serialize_project_for_client(proj, meta), "state_revision": proj.state_revision})

    # 真正落盘前再次读取最新 state_revision 执行乐观并发检查！
    latest_proj, latest_meta = store.load_project_and_meta()
    is_stale_conflict = req.base_revision is not None and req.base_revision != latest_proj.state_revision

    # 判断走「直接执行 + 一键撤回」还是「局部采纳方案卡片（机制 B）」
    need_partial_card = (
        is_stale_conflict
        or req.execution_mode == "propose"
        or len(actions) >= 3
        or any(k in user_msg_text for k in ("给几个建议", "给我建议", "先看看方案", "列出方案"))
    )

    if need_partial_card:
        prefix = (
            f"⚠️ 检测到你在 AI 生成方案期间手动调整了时间轴（rev #{req.base_revision} → #{latest_proj.state_revision}），为防止覆盖最新状态，已转为待确认卡片：\n"
            if is_stale_conflict
            else ""
        )
        ai_msg = mem.append_message(
            "assistant",
            prefix + reply_txt + "（可勾选局部采纳、微调参数或单项重生成）",
            intent="edit",
            mode="conflict" if is_stale_conflict else "proposal",
            actions=serialize_actions(actions),
            state_revision=latest_proj.state_revision,
        )
        store.save_memory(mem)
        return ok_response(
            {
                "message": ai_msg,
                "edl": serialize_project_for_client(latest_proj, latest_meta),
                "state_revision": latest_proj.state_revision,
            }
        )

    # 单步/双步明确指令且无并发冲突：直接通过受约束执行引擎落地 + 附带一键撤回快照
    mgr = store.load_version_manager()
    ver_before = mgr.current.version
    updated_edl, applied, warnings = mgr.apply_actions(actions, instruction=user_msg_text)
    if applied:
        store.save_project(updated_edl, meta=latest_meta, save_version_snapshot=True)
        last_hist = updated_edl.edit_history[-1] if updated_edl.edit_history else {}
        cascades = last_hist.get("cascade_notes", [])
        ai_msg = mem.append_message(
            "assistant",
            reply_txt,
            intent="edit",
            mode="executed",
            actions=serialize_actions(actions),
            applied_summaries=applied,
            cascade_notes=cascades,
            warnings=warnings,
            version_before=ver_before,
            version_after=updated_edl.version,
            state_revision=updated_edl.state_revision,
        )
        store.save_memory(mem)
        return ok_response(
            {
                "message": ai_msg,
                "edl": serialize_project_for_client(updated_edl, latest_meta),
                "state_revision": updated_edl.state_revision,
            }
        )

    # 若全部动作被锁定拦截或校验回绝
    warn_str = "；".join(warnings) if warnings else "未产生有效变更"
    ai_msg = mem.append_message(
        "assistant",
        f"操作未执行：{warn_str}",
        intent="edit",
        mode="qa",
        warnings=warnings,
        state_revision=latest_proj.state_revision,
    )
    store.save_memory(mem)
    return ok_response(
        {
            "message": ai_msg,
            "edl": serialize_project_for_client(latest_proj, latest_meta),
            "state_revision": latest_proj.state_revision,
        }
    )


@router.post("/projects/{pid}/copilot/apply-partial")
def apply_partial_proposal(pid: str, req: CopilotApplyPartialReq) -> dict[str, Any]:
    """[机制 B：局部采纳执行] 执行用户在方案卡片中勾选并可能微调过参数的子集操作，同样支持乐观锁与一键撤回。"""
    try:
        store = ProjectStore(pid)
        cur_proj, meta = store.load_project_and_meta()
        mgr = store.load_version_manager()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if req.base_revision is not None and req.base_revision != cur_proj.state_revision:
        raise HTTPException(
            status_code=409,
            detail=f"时间轴已发生新变化（#{req.base_revision} → #{cur_proj.state_revision}），请刷新确认后再应用。",
        )

    domain_actions = [
        EditAction(
            action_id=a.action_id or f"act_{idx}",
            action_type=a.action_type,
            description=a.description or a.action_type,
            params=a.params,
            enabled=a.enabled,
            risk_level=a.risk_level,
            cascade_effects=a.cascade_effects,
        )
        for idx, a in enumerate(req.actions, start=1)
    ]

    mem = store.load_memory()
    rejected = [a.description for a in domain_actions if not a.enabled and a.description]
    if rejected:
        mem.rejected_suggestions.extend(rejected)

    ver_before = mgr.current.version
    updated_edl, applied, warnings = mgr.apply_actions(domain_actions, instruction="局部采纳 AI 方案")
    if not applied:
        raise HTTPException(status_code=400, detail="；".join(warnings) or "未勾选任何可执行操作")

    store.save_project(updated_edl, meta=meta, save_version_snapshot=True)
    cascades = updated_edl.edit_history[-1].get("cascade_notes", []) if updated_edl.edit_history else []

    target_msg = None
    for m in mem.chat_messages:
        if m.get("message_id") == req.message_id:
            m["mode"] = "executed"
            m["actions"] = [a.__dict__ for a in domain_actions]
            m["applied_summaries"] = applied
            m["cascade_notes"] = cascades
            m["warnings"] = warnings
            m["version_before"] = ver_before
            m["version_after"] = updated_edl.version
            m["state_revision"] = updated_edl.state_revision
            target_msg = m
            break
    store.save_memory(mem)

    return ok_response(
        {
            "message": target_msg,
            "edl": serialize_project_for_client(updated_edl, meta),
            "applied": applied,
            "cascade_notes": cascades,
            "warnings": warnings,
            "state_revision": updated_edl.state_revision,
        }
    )


@router.post("/projects/{pid}/copilot/regenerate-item")
def regenerate_proposal_item(pid: str, req: CopilotRegenItemReq) -> dict[str, Any]:
    """[机制 B：单项重生成] 仅重新生成多步方案卡片中的指定第 k 项操作。"""
    try:
        store = ProjectStore(pid)
        proj, meta = store.load_project_and_meta()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    mem = store.load_memory()
    target_msg = next((m for m in mem.chat_messages if m.get("message_id") == req.message_id), None)
    if not target_msg:
        raise HTTPException(status_code=404, detail=f"未找到消息 {req.message_id}")

    acts = list(target_msg.get("actions", []))
    if req.action_index >= len(acts):
        raise HTTPException(status_code=400, detail="操作索引越界")

    mm_idx = store.load_multimodal_index(proj)
    prefs = load_global_preferences()
    ctx_10d = build_10d_project_context(proj, mm_idx, mem, prefs, extra_meta=meta)
    new_act = regenerate_single_action_item(proj, ctx_10d, acts[req.action_index], req.user_hint, load_ai_config())
    acts[req.action_index] = new_act.__dict__
    target_msg["actions"] = acts
    store.save_memory(mem)

    tracker = store.load_metrics()
    tracker.record_tokens("copilot_regen_item", consume_token_usage())
    store.save_metrics(tracker)

    return ok_response({"message": target_msg, "regenerated_action": new_act.__dict__})


@router.post("/projects/{pid}/copilot/revert/{message_id}")
def revert_copilot_message(pid: str, message_id: str) -> dict[str, Any]:
    """[一键原子撤回] 将某条 AI 对话执行的全部主动作与级联变更一次性无损回滚至执行前快照。"""
    try:
        store = ProjectStore(pid)
        cur_proj, meta = store.load_project_and_meta()
        mgr = store.load_version_manager()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    mem = store.load_memory()
    target_msg = next((m for m in mem.chat_messages if m.get("message_id") == message_id), None)
    if not target_msg:
        raise HTTPException(status_code=404, detail=f"未找到消息 {message_id}")

    ver_before = target_msg.get("version_before")
    if ver_before is None:
        raise HTTPException(status_code=400, detail="该消息没有可回退的前置版本快照")

    try:
        restored = mgr.rollback(int(ver_before), current_revision=cur_proj.state_revision)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    restored.ui_state = cur_proj.ui_state
    store.save_project(restored, meta=meta, save_version_snapshot=False)
    target_msg["reverted"] = True
    store.save_memory(mem)

    return ok_response(
        {
            "message": target_msg,
            "edl": serialize_project_for_client(restored, meta),
            "restored_version": restored.version,
            "state_revision": restored.state_revision,
        }
    )


@router.get("/projects/{pid}/memory")
def get_project_memory(pid: str) -> dict[str, Any]:
    try:
        store = ProjectStore(pid)
        store.load_project_and_meta()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    mem = store.load_memory()
    return ok_response(
        {
            "style_constraints": mem.style_constraints,
            "pacing_note": mem.pacing_note,
            "transition_note": mem.transition_note,
            "subtitle_note": mem.subtitle_note,
            "rejected_suggestions": mem.rejected_suggestions,
        }
    )


@router.put("/projects/{pid}/memory")
def update_project_memory(pid: str, req: ProjectMemoryUpdateReq) -> dict[str, Any]:
    try:
        store = ProjectStore(pid)
        store.load_project_and_meta()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    mem = store.load_memory()
    if req.style_constraints is not None:
        mem.style_constraints = [s.strip() for s in req.style_constraints if s.strip()]
    if req.pacing_note is not None:
        mem.pacing_note = req.pacing_note.strip()
    if req.transition_note is not None:
        mem.transition_note = req.transition_note.strip()
    if req.subtitle_note is not None:
        mem.subtitle_note = req.subtitle_note.strip()
    if req.clear_chat_history:
        mem.chat_messages = []
    store.save_memory(mem)

    if req.promote_to_global_rule.strip():
        prefs = load_global_preferences()
        rule = req.promote_to_global_rule.strip()
        if rule not in prefs.custom_rules:
            prefs.custom_rules.append(rule)
            save_global_preferences(prefs)

    return ok_response(mem.to_dict())


@router.get("/preferences")
def get_user_preferences() -> dict[str, Any]:
    return ok_response(load_global_preferences().to_dict())


@router.put("/preferences")
def update_user_preferences(req: UserPreferencesUpdateReq) -> dict[str, Any]:
    prefs = load_global_preferences()
    if req.default_aspect_ratio is not None:
        prefs.default_aspect_ratio = req.default_aspect_ratio
    if req.default_subtitle_mode is not None:
        prefs.default_subtitle_mode = req.default_subtitle_mode
    if req.pacing_habit is not None:
        prefs.pacing_habit = req.pacing_habit
    if req.transition_habit is not None:
        prefs.transition_habit = req.transition_habit
    if req.default_bgm_ducking is not None:
        prefs.default_bgm_ducking = req.default_bgm_ducking
    if req.default_keep_original_audio is not None:
        prefs.default_keep_original_audio = req.default_keep_original_audio
    if req.preferred_execution_mode is not None:
        prefs.preferred_execution_mode = req.preferred_execution_mode
    if req.custom_rules is not None:
        prefs.custom_rules = [r.strip() for r in req.custom_rules if r.strip()]
    save_global_preferences(prefs)
    return ok_response(prefs.to_dict())
