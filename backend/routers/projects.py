from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, HTTPException

from backend.schemas import CreateProjectReq, ShotPlanReq, ToggleShotPlanReq, ok_response
from backend.storage import (
    ProjectStore,
    delete_project_dir,
    list_all_projects,
    load_ai_config,
    serialize_project_for_client,
)
from core.ai_client import consume_token_usage
from core.shot_planner import detect_missing_shots, generate_shot_checklist, generate_shot_checklist_with_source

router = APIRouter(prefix="/projects", tags=["Projects & Shot Planning"])


@router.get("")
def get_projects(status: str = "") -> dict[str, Any]:
    return ok_response(list_all_projects(status_filter=status))


@router.post("")
def create_project(req: CreateProjectReq) -> dict[str, Any]:
    store = ProjectStore.create_new(
        title=req.title.strip(),
        theme=req.theme,
        aspect_ratio=req.aspect_ratio,
        target_duration_sec=req.target_duration_sec,
    )
    proj, meta = store.load_project_and_meta()
    # 仅在用户需要拍前策划时才调用 AI 生成清单；若直接导入已有素材则毫秒级跳过
    if req.generate_shot_plan:
        proj.shot_plan = generate_shot_checklist(proj.theme, proj.title, proj.target_duration_sec, ai_config=load_ai_config())
        store.save_project(proj, meta=meta, save_version_snapshot=False)
    return ok_response(serialize_project_for_client(proj, meta))


@router.get("/{pid}")
def get_project_detail(pid: str) -> dict[str, Any]:
    try:
        store = ProjectStore(pid)
        proj, meta = store.load_project_and_meta()
        return ok_response(serialize_project_for_client(proj, meta))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/{pid}")
def remove_project(pid: str) -> dict[str, Any]:
    try:
        freed_kb = delete_project_dir(pid)
        return ok_response({"deleted": True, "freed_kb": freed_kb})
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{pid}/shot-plan")
def create_shot_plan(pid: str, req: ShotPlanReq) -> dict[str, Any]:
    try:
        store = ProjectStore(pid)
        proj, meta = store.load_project_and_meta()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    t0 = time.perf_counter()
    prev_descs = [p.description for p in proj.shot_plan]
    if req.title and req.title.strip():
        proj.title = req.title.strip()
    if req.theme and req.theme.strip():
        proj.theme = req.theme.strip()
    if req.aspect_ratio and req.aspect_ratio.strip():
        proj.aspect_ratio = req.aspect_ratio.strip()
    if req.target_duration_sec is not None and req.target_duration_sec >= 5.0:
        proj.target_duration_sec = float(req.target_duration_sec)

    plan_items, used_llm = generate_shot_checklist_with_source(
        theme=proj.theme,
        title=proj.title,
        target_duration_sec=proj.target_duration_sec,
        user_hint=req.user_hint,
        ai_config=load_ai_config(),
        previous_descriptions=prev_descs,
        regenerate=True,
    )
    proj.shot_plan = plan_items
    store.save_project(proj, meta=meta, save_version_snapshot=False)
    tracker = store.load_metrics()
    tracker.record_stage("shot_plan", time.perf_counter() - t0)
    tracker.record_tokens("shot_plan", consume_token_usage())
    store.save_metrics(tracker)
    return ok_response(
        {
            "shot_plan": [p.__dict__ for p in proj.shot_plan],
            "used_llm": used_llm,
            "project": serialize_project_for_client(proj, meta),
        }
    )


@router.patch("/{pid}/shot-plan/{plan_id}")
def toggle_shot_plan_item(pid: str, plan_id: str, req: ToggleShotPlanReq) -> dict[str, Any]:
    try:
        store = ProjectStore(pid)
        proj, meta = store.load_project_and_meta()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    for item in proj.shot_plan:
        if item.plan_id == plan_id:
            item.completed = req.completed
            break
    store.save_project(proj, meta=meta, save_version_snapshot=False)
    return ok_response({"shot_plan": [p.__dict__ for p in proj.shot_plan]})


@router.get("/{pid}/shot-gaps")
def get_shot_gaps(pid: str) -> dict[str, Any]:
    try:
        store = ProjectStore(pid)
        proj, _ = store.load_project_and_meta()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    return ok_response(detect_missing_shots(proj.assets, proj.shot_plan))
