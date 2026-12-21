from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.schemas import ok_response
from backend.storage import (
    ProjectStore,
    load_global_preferences,
    serialize_project_for_client,
)
from core.adapters import AdapterInput, default_adapter_registry
from core.context_builder import build_10d_project_context
from core.dependency_checker import analyze_action_dependencies
from core.media_probe import extract_basic_metadata
from core.models import EditAction

router = APIRouter(tags=["Third-Party Capability Adapters"])


class AdapterInvokeReq(BaseModel):
    user_intent: str = ""
    params: Dict[str, Any] = Field(default_factory=dict)
    auto_apply: bool = False
    base_revision: Optional[int] = None


def ingest_adapter_video_artifacts(store: ProjectStore, proj: Any, meta: dict[str, Any], out: Any) -> list[EditAction]:
    """将适配器生成的独立视频资产（如手绘章节片头 MP4）安全入库为标准 MediaAsset，并返回 add_clip 指令。"""
    extra_actions: list[EditAction] = []
    uploads_dir = store.dir / "uploads"
    kf_dir = store.dir / "keyframes"
    uploads_dir.mkdir(parents=True, exist_ok=True)

    for art in out.artifacts:
        if art.artifact_type != "video_clip":
            continue
        src = Path(art.file_path)
        if not src.exists():
            continue
        next_idx = len(proj.assets) + 1
        aid = f"asset_{next_idx:02d}"
        fname = str(art.meta.get("filename") or src.name)
        dest = uploads_dir / f"{aid}_{src.name}"
        shutil.copy2(src, dest)

        asset = extract_basic_metadata(dest, asset_id=aid, keyframe_dir=kf_dir, capture_order=next_idx)
        asset.filename = fname
        asset.shot_scale = "中景"
        asset.scene_summary = f"手绘动画章节卡：{art.meta.get('title', fname)}"
        asset.visual_tags = ["手绘片头", str(art.meta.get("style_name", "手绘"))]
        asset.analyzed = True
        asset.index_level = "L2"
        asset.quality_score = 0.96
        proj.assets.append(asset)

        ins_idx = int(art.meta.get("insert_index", 0))
        extra_actions.append(
            EditAction.create(
                "add_clip",
                f"将手绘章节卡「{fname}」插入片头第 {ins_idx + 1} 位",
                {
                    "asset_id": asset.asset_id,
                    "in_sec": 0.0,
                    "out_sec": round(asset.duration_sec, 2),
                    "insert_index": ins_idx,
                },
            )
        )

    if extra_actions:
        store.save_project(proj, meta=meta, save_version_snapshot=False)
    return extra_actions


@router.get("/adapters")
def list_adapters(category: Optional[str] = None) -> dict[str, Any]:
    """懒加载查询所有已注册的第三方开源能力适配器元数据与实时健康状态。"""
    items = default_adapter_registry.list_all(category=category)  # type: ignore[arg-type]
    return ok_response({"adapters": items, "total": len(items)})


@router.post("/projects/{pid}/adapters/{adapter_id}/invoke")
def invoke_project_adapter(pid: str, adapter_id: str, req: AdapterInvokeReq) -> dict[str, Any]:
    """在只读上下文与沙箱隔离中调用指定适配器，并将标准 EditAction 统一收口到执行引擎。"""
    try:
        store = ProjectStore(pid)
        proj, meta = store.load_project_and_meta()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    mm_idx = store.load_multimodal_index(proj)
    mem = store.load_memory()
    prefs = load_global_preferences()
    ctx_10d = build_10d_project_context(proj, mm_idx, mem, prefs, extra_meta=meta)

    params = dict(req.params)
    if adapter_id == "audio_rhythm.pdoom" and not params.get("bgm_path") and meta.get("bgm_path"):
        params["bgm_path"] = meta["bgm_path"]

    temp_dir = store.dir / "adapter_artifacts"
    temp_dir.mkdir(parents=True, exist_ok=True)
    inp = AdapterInput(
        project_id=pid,
        state_revision=proj.state_revision,
        context_10d=ctx_10d,
        user_intent=req.user_intent,
        params=params,
        workspace_temp_dir=str(temp_dir),
    )
    out = default_adapter_registry.invoke(adapter_id, inp)

    # 若适配器产出了独立视频资产（如手绘片头 MP4），自动入库并生成标准 add_clip 指令
    ingested_actions = ingest_adapter_video_artifacts(store, proj, meta, out)
    domain_actions = [EditAction(**a) for a in out.proposed_actions] + ingested_actions
    if domain_actions:
        analyze_action_dependencies(proj, domain_actions)

    applied: list[str] = []
    warnings: list[str] = list(out.warnings)
    if req.auto_apply and domain_actions:
        if req.base_revision is not None and req.base_revision != proj.state_revision:
            raise HTTPException(
                status_code=409,
                detail=f"时间轴已发生新变化（#{req.base_revision} → #{proj.state_revision}），请刷新后再应用。",
            )
        mgr = store.load_version_manager()
        updated_edl, applied, w_apply = mgr.apply_actions(domain_actions, instruction=f"应用适配器 {adapter_id}")
        warnings.extend(w_apply)
        if applied:
            store.save_project(updated_edl, meta=meta, save_version_snapshot=True)
            proj = updated_edl

    return ok_response(
        {
            "adapter_output": {
                **out.to_dict(),
                "proposed_actions": [a.__dict__ for a in domain_actions],
            },
            "applied": applied,
            "warnings": warnings,
            "edl": serialize_project_for_client(proj, meta),
        }
    )
