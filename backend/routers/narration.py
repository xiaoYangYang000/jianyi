from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException

from backend.schemas import ParseNarrationReq, TranscribeReq, ok_response
from backend.storage import ProjectStore, load_ai_config
from core.ai_client import consume_token_usage, transcribe_audio_file
from core.narration_parser import parse_narration_structure
from core.renderer import extract_audio_for_asr

router = APIRouter(prefix="/projects/{pid}/narration", tags=["Narration & ASR"])


def _infer_project_intent(theme: str, roles: list[str], sentiments: list[str]) -> str:
    if "critical" in sentiments:
        return "真实测评与避雷建议"
    if "探店" in theme:
        return "特色探店体验分享"
    if "旅行" in theme:
        return "城市漫游与旅行故事记录"
    return "轻松个人日常生活表达"


@router.get("")
def get_narration_state(pid: str) -> dict[str, Any]:
    try:
        store = ProjectStore(pid)
        proj, meta = store.load_project_and_meta()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    return ok_response(
        {
            "inputs": meta.get("narration_inputs", []),
            "segments": [s.__dict__ for s in proj.narrative_segments],
            "fact_checks": [{**f.__dict__, "final_value": f.final_value} for f in proj.fact_checks],
            "intent": proj.intent,
        }
    )


@router.post("/transcribe")
def transcribe_narration(pid: str, req: TranscribeReq) -> dict[str, Any]:
    try:
        store = ProjectStore(pid)
        proj, meta = store.load_project_and_meta()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    ai_cfg = load_ai_config()
    audio_dir = store.dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []

    t0 = time.perf_counter()

    if req.use_uploaded_audio:
        up_audio = meta.get("uploaded_audio_path", "")
        if not up_audio or not Path(up_audio).exists():
            raise HTTPException(status_code=400, detail="尚未上传独立口述音频文件。")
        ok, txt = transcribe_audio_file(up_audio, ai_cfg)
        results.append({"source_asset_id": "", "ok": ok, "text": txt if ok else "", "message": txt})
    else:
        targets = [a for a in proj.assets if (not req.asset_ids or a.asset_id in req.asset_ids) and not a.excluded]
        for asset in targets:
            mp3 = extract_audio_for_asr(asset.file_path, audio_dir / f"{asset.asset_id}_asr.mp3")
            if not mp3:
                results.append(
                    {"source_asset_id": asset.asset_id, "ok": False, "text": "", "message": "该视频无音轨"}
                )
                continue
            ok, txt = transcribe_audio_file(mp3, ai_cfg)
            results.append(
                {
                    "source_asset_id": asset.asset_id,
                    "ok": ok,
                    "text": txt if ok else "",
                    "message": "转写成功" if ok else txt,
                }
            )

    valid_inputs = [{"text": r["text"], "source_asset_id": r["source_asset_id"]} for r in results if r["ok"] and r["text"]]
    if valid_inputs:
        meta["narration_inputs"] = valid_inputs
        store.save_project(proj, meta=meta, save_version_snapshot=False)

    tracker = store.load_metrics()
    tracker.record_stage("narration_asr", time.perf_counter() - t0)
    store.save_metrics(tracker)
    return ok_response({"transcripts": results})


@router.post("/parse")
def parse_narration(pid: str, req: ParseNarrationReq) -> dict[str, Any]:
    try:
        store = ProjectStore(pid)
        proj, meta = store.load_project_and_meta()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    t0 = time.perf_counter()
    raw_list = [{"text": x.text.strip(), "source_asset_id": x.source_asset_id} for x in req.inputs if x.text.strip()]
    segs, facts = parse_narration_structure(raw_list, theme=proj.theme, ai_config=load_ai_config())
    intent = _infer_project_intent(proj.theme, [s.role for s in segs], [s.sentiment for s in segs]) if segs else ""

    proj.narrative_segments = segs
    proj.fact_checks = facts
    proj.intent = intent
    meta["narration_inputs"] = raw_list
    store.save_project(proj, meta=meta, save_version_snapshot=False)

    tracker = store.load_metrics()
    tracker.record_stage("narration_parse", time.perf_counter() - t0)
    tracker.record_tokens("narration_parse", consume_token_usage())
    store.save_metrics(tracker)

    return ok_response(
        {
            "segments": [s.__dict__ for s in segs],
            "fact_checks": [{**f.__dict__, "final_value": f.final_value} for f in facts],
            "intent": intent,
        }
    )
