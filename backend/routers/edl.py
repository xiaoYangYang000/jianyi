from __future__ import annotations

import shutil
import time
from typing import Any, Optional

from fastapi import APIRouter, HTTPException

from backend.schemas import (
    ApplyActionsReq,
    ConfirmFactReq,
    GenerateEdlReq,
    ParseNlActionReq,
    RollbackReq,
    ok_response,
)
from backend.storage import ProjectStore, load_ai_config, serialize_project_for_client
from core.ai_client import consume_token_usage
from core.edl_manager import parse_nl_edit_actions, validate_edl
from core.models import EditAction
from core.sequence_optimizer import build_alternative_edls, build_director_cut_edl, build_optimized_edl

router = APIRouter(prefix="/projects/{pid}", tags=["EDL Rough Cut & Editing Control"])


@router.post("/edl/generate")
def generate_project_edl(pid: str, req: GenerateEdlReq) -> dict[str, Any]:
    try:
        store = ProjectStore(pid)
        proj, meta = store.load_project_and_meta()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if not proj.assets:
        raise HTTPException(status_code=400, detail="请先导入视频素材后再生成智能剪辑。")

    t0 = time.perf_counter()
    target_dur = req.target_duration_sec or proj.target_duration_sec
    ratio = req.aspect_ratio or proj.aspect_ratio
    d_prompt = req.director_prompt if req.director_prompt is not None else proj.director_prompt

    if req.cut_mode == "narration_1v1":
        new_edl = build_optimized_edl(
            title=proj.title,
            theme=proj.theme,
            assets=proj.assets,
            segments=proj.narrative_segments,
            fact_checks=proj.fact_checks,
            target_duration_sec=target_dur,
            aspect_ratio=ratio,
            ai_config=load_ai_config(),
            project_id=proj.project_id,
        )
    else:
        new_edl = build_director_cut_edl(
            title=proj.title,
            theme=proj.theme,
            assets=proj.assets,
            director_prompt=d_prompt,
            subtitle_mode=req.subtitle_mode,
            segments=proj.narrative_segments,
            fact_checks=proj.fact_checks,
            target_duration_sec=target_dur,
            aspect_ratio=ratio,
            ai_config=load_ai_config(),
            project_id=proj.project_id,
        )
    new_edl.shot_plan = proj.shot_plan
    new_edl.intent = proj.intent
    new_edl.ui_state = proj.ui_state
    new_edl.state_revision = proj.state_revision + 1
    new_edl.metrics.update(proj.metrics)

    errors = validate_edl(new_edl)
    if errors:
        raise HTTPException(status_code=400, detail=f"生成的 EDL 未通过校验：{'；'.join(errors)}")

    # 重置版本历史栈为新的初版 v1
    if store.versions_dir.exists():
        shutil.rmtree(store.versions_dir, ignore_errors=True)
    store.versions_dir.mkdir(parents=True, exist_ok=True)
    meta["renders"] = {}
    store.save_project(new_edl, meta=meta, save_version_snapshot=True)

    alts = [a.to_dict() for a in build_alternative_edls(new_edl)] if req.mode == "multi" else []

    tracker = store.load_metrics()
    tracker.record_stage("edl_generate", time.perf_counter() - t0)
    tracker.record_tokens("edl_generate", consume_token_usage())
    store.save_metrics(tracker)

    return ok_response(
        {
            "edl": serialize_project_for_client(new_edl, meta),
            "alternatives": alts,
            "validation_errors": [],
        }
    )


@router.get("/edl/current")
def get_current_edl(pid: str) -> dict[str, Any]:
    try:
        store = ProjectStore(pid)
        proj, meta = store.load_project_and_meta()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    versions = []
    if store.versions_dir.exists():
        for vf in sorted(store.versions_dir.glob("v*.json")):
            try:
                versions.append(int(vf.stem.lstrip("v")))
            except ValueError:
                continue
    return ok_response({"edl": serialize_project_for_client(proj, meta), "versions": sorted(versions) or [proj.version]})


@router.post("/facts/{fid}/confirm")
def confirm_fact_item(pid: str, fid: str, req: ConfirmFactReq) -> dict[str, Any]:
    if not req.new_value.strip():
        raise HTTPException(status_code=400, detail="核对值不能为空。")
    try:
        store = ProjectStore(pid)
        cur_proj, meta = store.load_project_and_meta()
        mgr = store.load_version_manager()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if req.base_revision is not None and req.base_revision != cur_proj.state_revision:
        raise HTTPException(
            status_code=409,
            detail=f"工程状态已发生变化（base_revision={req.base_revision} != 当前 {cur_proj.state_revision}），已拦截过期修改方案。",
        )

    act = EditAction.create(
        "update_fact",
        f"核对事实并同步字幕 → {req.new_value.strip()}",
        {"fact_id": fid, "new_value": req.new_value.strip()},
    )
    updated, applied, warnings = mgr.apply_actions([act], instruction="事实核对卡确认")
    if not applied:
        raise HTTPException(status_code=404, detail=f"未找到事实项 {fid} 或修改未生效。")

    store.save_project(updated, meta=meta, save_version_snapshot=True)
    return ok_response({"edl": serialize_project_for_client(updated, meta), "warnings": warnings})


@router.post("/edl/actions/parse")
def parse_nl_actions(pid: str, req: ParseNlActionReq) -> dict[str, Any]:
    try:
        store = ProjectStore(pid)
        proj, _ = store.load_project_and_meta()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if not proj.timeline:
        raise HTTPException(status_code=400, detail="尚未生成粗剪时间线。")

    actions = parse_nl_edit_actions(proj, req.instruction, ai_config=load_ai_config())
    tracker = store.load_metrics()
    tracker.record_tokens("nl_refine", consume_token_usage())
    store.save_metrics(tracker)
    return ok_response({"proposed_actions": [a.__dict__ for a in actions]})


@router.post("/edl/actions/apply")
def apply_edl_actions(pid: str, req: ApplyActionsReq) -> dict[str, Any]:
    try:
        store = ProjectStore(pid)
        cur_proj, meta = store.load_project_and_meta()
        mgr = store.load_version_manager()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if req.base_revision is not None and req.base_revision != cur_proj.state_revision:
        raise HTTPException(
            status_code=409,
            detail=f"工程状态已发生变化（base_revision={req.base_revision} != 当前 {cur_proj.state_revision}），已拦截过期修改方案。",
        )

    domain_actions = [
        EditAction(
            action_id=a.action_id or f"act_{idx}",
            action_type=a.action_type,
            description=a.description or a.action_type,
            params=a.params,
            enabled=a.enabled,
        )
        for idx, a in enumerate(req.actions, start=1)
    ]
    updated, applied, warnings = mgr.apply_actions(domain_actions, instruction=req.instruction)
    if applied:
        store.save_project(updated, meta=meta, save_version_snapshot=True)

    return ok_response(
        {
            "edl": serialize_project_for_client(updated, meta),
            "applied": applied,
            "warnings": warnings,
            "versions": mgr.versions,
        }
    )


@router.get("/edl/versions")
def list_edl_versions(pid: str, from_v: Optional[int] = None, to_v: Optional[int] = None) -> dict[str, Any]:
    try:
        store = ProjectStore(pid)
        proj, _ = store.load_project_and_meta()
        if not proj.timeline:
            return ok_response({"versions": [], "current_version": proj.version, "history": [], "diff": None})
        mgr = store.load_version_manager()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    diff = None
    if from_v is not None and to_v is not None and from_v in mgr.versions and to_v in mgr.versions:
        diff = mgr.diff_versions(from_v, to_v)
    elif len(mgr.versions) >= 2:
        diff = mgr.diff_versions(mgr.versions[0], mgr.current.version)

    # 收集全部分支历史记录
    latest_v = max(mgr.versions)
    history = mgr.get_version(latest_v).edit_history
    return ok_response(
        {
            "versions": mgr.versions,
            "current_version": mgr.current.version,
            "history": history,
            "diff": diff,
        }
    )


@router.post("/edl/rollback")
def rollback_edl_version(pid: str, req: RollbackReq) -> dict[str, Any]:
    try:
        store = ProjectStore(pid)
        cur_proj, meta = store.load_project_and_meta()
        mgr = store.load_version_manager()
        restored = mgr.rollback(req.target_version, current_revision=cur_proj.state_revision)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    store.save_project(restored, meta=meta, save_version_snapshot=False)
    return ok_response({"edl": serialize_project_for_client(restored, meta), "versions": mgr.versions})
