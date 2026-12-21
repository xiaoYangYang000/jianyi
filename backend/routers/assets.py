from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, BackgroundTasks, File, Form, HTTPException, UploadFile

from backend.schemas import AnalyzeAssetsReq, PatchAssetReq, ok_response
from backend.storage import (
    ProjectStore,
    load_ai_config,
    path_to_media_url,
    serialize_asset_for_client,
)
from core.ai_client import analyze_asset_with_vlm, consume_token_usage
from core.media_probe import compute_bandwidth_stats, extract_basic_metadata, probe_video_asset
from core.models import VALID_SHOT_SCALES

router = APIRouter(prefix="/projects/{pid}/assets", tags=["Assets & Media Analysis"])

UPLOAD_CHUNK_BYTES = 1024 * 1024  # 1MB 流式分块写入，恒定低内存占用
MAX_SINGLE_FILE_BYTES = 2 * 1024 * 1024 * 1024  # 单文件保护上限 2GB


async def _stream_save_upload(uf: UploadFile, dest: Path, max_bytes: int = MAX_SINGLE_FILE_BYTES) -> int:
    """以 1MB 分块流式将上传文件直接写入磁盘，避免大视频一次性读入内存导致 OOM。"""
    written = 0
    try:
        with dest.open("wb") as out_f:
            while True:
                chunk = await uf.read(UPLOAD_CHUNK_BYTES)
                if not chunk:
                    break
                written += len(chunk)
                if written > max_bytes:
                    raise ValueError(f"单文件超过 {max_bytes // (1024 * 1024 * 1024)}GB 上限，请分段或压缩后再导入")
                out_f.write(chunk)
    except Exception:
        if dest.exists():
            dest.unlink(missing_ok=True)
        raise
    return written


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r"[^\w.\-\u4e00-\u9fa5]+", "_", name.strip())
    return cleaned or "media.mp4"


def _background_index_assets(pid: str, target_asset_ids: list[str]) -> None:
    """
    [状态 2：后台异步分析 · L1 → L2]
    用户导入新视频后于后台非阻塞运行 HSV 切分、三维画质体检与 480px 代表帧提取；
    写盘前重新加载最新 state.json，仅合并 L2 特征，绝不覆盖用户在此期间对时间轴的手动编辑！
    """
    try:
        store = ProjectStore(pid)
        proj0, _ = store.load_project_and_meta()
        kf_dir = store.dir / "keyframes"
        analyzed_map = {}
        for aid in target_asset_ids:
            asset = proj0.get_asset(aid)
            if asset and not asset.analyzed:
                res_a = probe_video_asset(
                    video_path=asset.file_path,
                    asset_id=asset.asset_id,
                    keyframe_dir=kf_dir,
                    capture_order=asset.capture_order,
                    sample_interval_sec=0.6,
                    location_hint=asset.location_hint,
                )
                res_a.index_level = "L2"
                analyzed_map[aid] = res_a

        latest_proj, latest_meta = store.load_project_and_meta()
        new_assets = []
        for cur_a in latest_proj.assets:
            if cur_a.asset_id in analyzed_map:
                an = analyzed_map[cur_a.asset_id]
                an.filename = cur_a.filename
                an.excluded = cur_a.excluded
                if cur_a.visual_tags:
                    an.visual_tags = cur_a.visual_tags
                if cur_a.scene_summary:
                    an.scene_summary = cur_a.scene_summary
                new_assets.append(an)
            else:
                new_assets.append(cur_a)
        latest_proj.assets = new_assets
        latest_proj.ai_perception_state = "synced"
        if latest_proj.status == "draft":
            latest_proj.status = "analyzed"
        bw = compute_bandwidth_stats(latest_proj.assets)
        latest_proj.metrics["bandwidth_stats"] = bw
        # 后台 L2 特征提取仅丰富只读多模态索引，不递增时间轴乐观锁 state_revision，避免误触发并发编辑冲突
        store.save_project(latest_proj, meta=latest_meta, save_version_snapshot=False)
    except Exception:
        try:
            s2 = ProjectStore(pid)
            p2, m2 = s2.load_project_and_meta()
            p2.ai_perception_state = "synced"
            s2.save_project(p2, meta=m2, save_version_snapshot=False)
        except Exception:
            pass


@router.post("/upload")
async def upload_assets(
    pid: str,
    background_tasks: BackgroundTasks,
    files: list[UploadFile] = File(...),
    kind: str = Form("video"),
    auto_index: bool = Form(True),
) -> dict[str, Any]:
    try:
        store = ProjectStore(pid)
        proj, meta = store.load_project_and_meta()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    uploads_dir = store.dir / "uploads"
    kf_dir = store.dir / "keyframes"
    audio_dir = store.dir / "audio"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    audio_dir.mkdir(parents=True, exist_ok=True)

    if kind in ("audio", "bgm"):
        f = files[0]
        fname = _safe_filename(f.filename or f"{kind}.mp3")
        dest = audio_dir / f"{kind}_{fname}"
        try:
            written = await _stream_save_upload(f, dest, max_bytes=200 * 1024 * 1024)
            if written == 0:
                dest.unlink(missing_ok=True)
                raise HTTPException(status_code=400, detail="音频文件内容为空")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if kind == "audio":
            meta["uploaded_audio_path"] = str(dest)
        else:
            meta["bgm_path"] = str(dest)
        store.save_project(proj, meta=meta, save_version_snapshot=False)
        return ok_response({"kind": kind, "media_url": path_to_media_url(pid, dest), "filename": fname})

    uploaded_list = []
    failed_list = []
    next_idx = len(proj.assets) + 1

    for uf in files:
        fname = _safe_filename(uf.filename or f"clip_{next_idx}.mp4")
        aid = f"asset_{next_idx:02d}"
        dest = uploads_dir / f"{aid}_{fname}"
        try:
            written = await _stream_save_upload(uf, dest)
            if written == 0:
                dest.unlink(missing_ok=True)
                failed_list.append({"filename": fname, "reason": "文件内容为空"})
                continue
            asset = extract_basic_metadata(dest, asset_id=aid, keyframe_dir=kf_dir, capture_order=next_idx)
            proj.assets.append(asset)
            uploaded_list.append(serialize_asset_for_client(pid, asset))
            next_idx += 1
        except Exception as exc:
            if dest.exists():
                dest.unlink(missing_ok=True)
            failed_list.append({"filename": fname, "reason": str(exc)})

    new_ids = [item["asset_id"] for item in uploaded_list]
    if new_ids:
        proj.bump_revision(f"导入 {len(new_ids)} 段新素材")
        if auto_index:
            proj.ai_perception_state = "indexing"
            background_tasks.add_task(_background_index_assets, pid, new_ids)

    store.save_project(proj, meta=meta, save_version_snapshot=False)
    return ok_response(
        {
            "uploaded": uploaded_list,
            "failed": failed_list,
            "state_revision": proj.state_revision,
            "ai_perception_state": proj.ai_perception_state,
        }
    )


@router.post("/analyze")
def analyze_project_assets(pid: str, req: AnalyzeAssetsReq) -> dict[str, Any]:
    try:
        store = ProjectStore(pid)
        proj, meta = store.load_project_and_meta()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if not proj.assets:
        raise HTTPException(status_code=400, detail="当前项目尚未导入视频素材。")

    t0 = time.perf_counter()
    kf_dir = store.dir / "keyframes"
    ai_cfg = load_ai_config()

    updated_assets = []
    for asset in proj.assets:
        analyzed = probe_video_asset(
            video_path=asset.file_path,
            asset_id=asset.asset_id,
            keyframe_dir=kf_dir,
            capture_order=asset.capture_order,
            sample_interval_sec=req.sample_interval_sec,
            location_hint=asset.location_hint,
        )
        analyzed.filename = asset.filename
        analyzed.excluded = asset.excluded
        if asset.visual_tags:
            analyzed.visual_tags = asset.visual_tags
        if asset.scene_summary:
            analyzed.scene_summary = asset.scene_summary
        if req.enable_vlm and ai_cfg.is_vlm_ready:
            analyze_asset_with_vlm(analyzed, ai_cfg)
        analyzed.index_level = "L2"
        updated_assets.append(analyzed)

    proj.assets = updated_assets
    proj.ai_perception_state = "synced"
    if proj.status == "draft":
        proj.status = "analyzed"
    bw = compute_bandwidth_stats(proj.assets)
    proj.metrics["bandwidth_stats"] = bw
    proj.bump_revision("完成素材三维体检与 L2 索引")
    store.save_project(proj, meta=meta, save_version_snapshot=False)

    elapsed = round(time.perf_counter() - t0, 2)
    tracker = store.load_metrics()
    tracker.bandwidth_stats = bw
    tracker.record_stage("assets_analyze", elapsed)
    tracker.record_tokens("vlm_analyze", consume_token_usage())
    store.save_metrics(tracker)

    return ok_response(
        {
            "assets": [serialize_asset_for_client(pid, a) for a in proj.assets],
            "bandwidth_stats": bw,
            "elapsed_sec": elapsed,
        }
    )


@router.get("")
def list_project_assets(pid: str, filter: str = "all") -> dict[str, Any]:
    try:
        store = ProjectStore(pid)
        proj, _ = store.load_project_and_meta()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    assets = proj.assets
    if filter == "low_quality":
        assets = [a for a in assets if a.is_shaky_or_blurry]
    elif filter == "selected":
        assets = [a for a in assets if not a.excluded]
    elif filter == "unselected":
        assets = [a for a in assets if a.excluded]

    return ok_response({"assets": [serialize_asset_for_client(pid, a) for a in assets]})


@router.patch("/{aid}")
def patch_asset(pid: str, aid: str, req: PatchAssetReq) -> dict[str, Any]:
    try:
        store = ProjectStore(pid)
        proj, meta = store.load_project_and_meta()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    asset = proj.get_asset(aid)
    if asset is None:
        raise HTTPException(status_code=404, detail=f"素材 {aid} 不存在")

    if req.filename is not None and req.filename.strip():
        asset.filename = req.filename.strip()[:80]
    if req.shot_scale is not None and req.shot_scale in VALID_SHOT_SCALES:
        asset.shot_scale = req.shot_scale
    if req.visual_tags is not None:
        asset.visual_tags = [t.strip() for t in req.visual_tags if t.strip()]
    if req.scene_summary is not None:
        asset.scene_summary = req.scene_summary.strip()
    if req.location_hint is not None:
        asset.location_hint = req.location_hint.strip()
    if req.excluded is not None:
        asset.excluded = req.excluded

    proj.bump_revision(f"更新素材 {aid} 元数据")
    store.save_project(proj, meta=meta, save_version_snapshot=False)
    return ok_response(serialize_asset_for_client(pid, asset))
