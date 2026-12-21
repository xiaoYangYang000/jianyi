from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from backend.schemas import AiSettingsReq, RenderReq, ok_response
from backend.storage import (
    ProjectStore,
    load_ai_config,
    path_to_media_url,
    project_dir,
    save_ai_config,
)
from core.ai_client import AIConfig, PROVIDER_PRESETS, test_ai_connection
from core.edl_manager import validate_edl
from core.renderer import render_edl_to_mp4

router = APIRouter(tags=["Render, Media Streaming & Settings"])


@router.post("/projects/{pid}/render")
def render_project_video(pid: str, req: RenderReq) -> dict[str, Any]:
    try:
        store = ProjectStore(pid)
        proj, meta = store.load_project_and_meta()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    errors = validate_edl(proj)
    if errors:
        raise HTTPException(status_code=400, detail=f"渲染前 EDL 校验失败：{'；'.join(errors)}")

    if req.aspect_ratio:
        proj.aspect_ratio = req.aspect_ratio

    renders_dir = store.dir / "renders"
    cache_dir = store.dir / "clip_cache"
    out_mp4 = renders_dir / f"{proj.project_id}_v{proj.version}_{req.resolution}.mp4"
    bgm_path = meta.get("bgm_path", "") if req.use_bgm else ""

    info = render_edl_to_mp4(
        project=proj,
        output_path=out_mp4,
        keep_audio=req.keep_audio,
        resolution=req.resolution,
        cache_dir=cache_dir,
        bgm_path=bgm_path or None,
    )
    proj.status = "exported"
    meta.setdefault("renders", {})[str(proj.version)] = info
    store.save_project(proj, meta=meta, save_version_snapshot=True)

    tracker = store.load_metrics()
    tracker.record_stage(f"render_v{proj.version}", info["render_elapsed_sec"])
    tracker.record_render(info)
    store.save_metrics(tracker)

    video_url = path_to_media_url(pid, out_mp4)
    return ok_response({**info, "video_url": video_url, "download_url": f"{video_url}?download=1"})


@router.get("/projects/{pid}/metrics")
def get_project_metrics(pid: str) -> dict[str, Any]:
    try:
        store = ProjectStore(pid)
        store.load_project_and_meta()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    return ok_response(store.load_metrics().to_dict())


@router.get("/media/{pid}/{rel_path:path}")
def serve_project_media(pid: str, rel_path: str, download: int = 0) -> FileResponse:
    pdir = project_dir(pid).resolve()
    target = (pdir / rel_path).resolve()
    if not str(target).startswith(str(pdir)) or not target.is_file():
        raise HTTPException(status_code=404, detail="媒体文件不存在")

    if download:
        return FileResponse(target, filename=target.name, media_type="application/octet-stream")
    return FileResponse(target)


@router.get("/settings/ai")
def get_ai_settings() -> dict[str, Any]:
    cfg = load_ai_config()
    masked = f"{cfg.api_key[:6]}...{cfg.api_key[-4:]}" if len(cfg.api_key) > 10 else ("***" if cfg.api_key else "")
    return ok_response(
        {
            "has_api_key": bool(cfg.api_key),
            "is_chat_ready": cfg.is_chat_ready,
            "is_vlm_ready": cfg.is_vlm_ready,
            "is_asr_ready": cfg.is_asr_ready,
            "masked_api_key": masked,
            "base_url": cfg.base_url,
            "chat_model": cfg.chat_model,
            "vlm_model": cfg.vlm_model,
            "asr_model": cfg.asr_model,
            "presets": PROVIDER_PRESETS,
        }
    )


@router.post("/settings/ai")
def update_ai_settings(req: AiSettingsReq) -> dict[str, Any]:
    existing = load_ai_config()
    key = req.api_key.strip() if req.api_key.strip() else existing.api_key
    cfg = AIConfig(
        api_key=key,
        base_url=req.base_url.strip(),
        chat_model=req.chat_model.strip(),
        vlm_model=req.vlm_model.strip(),
        asr_model=req.asr_model.strip(),
    )
    save_ai_config(cfg)
    return ok_response({"saved": True, "is_chat_ready": cfg.is_chat_ready, "is_vlm_ready": cfg.is_vlm_ready, "is_asr_ready": cfg.is_asr_ready})


@router.post("/settings/ai/test")
def test_ai_settings(req: AiSettingsReq) -> dict[str, Any]:
    existing = load_ai_config()
    key = req.api_key.strip() if req.api_key.strip() else existing.api_key
    cfg = AIConfig(
        api_key=key,
        base_url=req.base_url.strip(),
        chat_model=req.chat_model.strip(),
        vlm_model=req.vlm_model.strip(),
        asr_model=req.asr_model.strip(),
    )
    ok, msg = test_ai_connection(cfg)
    return ok_response({"ok": ok, "message": msg})
