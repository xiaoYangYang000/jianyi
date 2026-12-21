from __future__ import annotations

import json
import re
from dataclasses import dataclass

from core.ai_client import AIConfig, chat_json
from core.models import MediaAsset, NarrativeSegment


@dataclass
class CrossModalMatch:
    """[P0-2] 单个「口述段落 ↔ 视频镜头」的跨模态匹配评分明细。"""

    seg_id: str
    asset_id: str
    total_score: float
    semantic_score: float
    scale_score: float
    quality_score: float
    source_bonus: float
    blur_penalty: float
    explanation: str


def _bigram_jaccard(text_a: str, text_b: str) -> float:
    """中文字符 2-gram Jaccard 相似度（离线语义兜底，对短语变体鲁棒）。"""
    ca = re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", text_a.lower())
    cb = re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", text_b.lower())
    if len(ca) < 2 or len(cb) < 2:
        return 0.0
    sa = {ca[i : i + 2] for i in range(len(ca) - 1)}
    sb = {cb[i : i + 2] for i in range(len(cb) - 1)}
    inter = len(sa & sb)
    union = len(sa | sb)
    return inter / float(union) if union > 0 else 0.0


def _asset_text_repr(asset: MediaAsset) -> str:
    return " ".join(
        [
            asset.filename,
            asset.location_hint,
            asset.scene_summary,
            " ".join(asset.visual_tags),
            " ".join(k.scene_summary for k in asset.keyframes),
            " ".join(t for k in asset.keyframes for t in k.visual_tags),
        ]
    ).strip()


def _try_llm_semantic_matrix(
    segments: list[NarrativeSegment],
    assets: list[MediaAsset],
    ai_config: AIConfig | None,
) -> dict[tuple[str, str], float]:
    """若配置了大模型，则对所有 (口述段落, 镜头) 对进行 0~100 的语义相关性批量打分。"""
    system_prompt = (
        "你是跨模态视频剪辑匹配专家。请评估每段口述与每个实拍视频画面的语义匹配度（0~100整数），"
        '严格返回 JSON：{"scores":[{"seg_id":"seg_01","asset_id":"asset_01","score":88}]}。'
    )
    payload = {
        "segments": [
            {"seg_id": s.seg_id, "clean_text": s.clean_text, "role": s.role, "keywords": s.keywords}
            for s in segments
        ],
        "assets": [
            {
                "asset_id": a.asset_id,
                "filename": a.filename,
                "scene_summary": a.scene_summary,
                "visual_tags": a.visual_tags,
                "shot_scale": a.shot_scale,
                "location_hint": a.location_hint,
            }
            for a in assets
        ],
    }
    res = chat_json(ai_config, system_prompt, json.dumps(payload, ensure_ascii=False))
    out: dict[tuple[str, str], float] = {}
    if res and isinstance(res.get("scores"), list):
        for item in res["scores"]:
            sid = str(item.get("seg_id", ""))
            aid = str(item.get("asset_id", ""))
            try:
                sc = max(0.0, min(100.0, float(item.get("score", 0.0))))
                out[(sid, aid)] = sc
            except Exception:
                continue
    return out


def compute_cross_modal_matrix(
    segments: list[NarrativeSegment],
    assets: list[MediaAsset],
    ai_config: AIConfig | None = None,
) -> dict[tuple[str, str], CrossModalMatch]:
    """
    [P0-2] 计算 N×M 跨模态匹配矩阵：
    综合 5 个维度：语义相关性（LLM/关键词+2-gram）+ 景别匹配 + 原声来源亲和度 + 画质分 - 废片强惩罚。
    """
    llm_scores = _try_llm_semantic_matrix(segments, assets, ai_config)
    matrix: dict[tuple[str, str], CrossModalMatch] = {}

    for seg in segments:
        for asset in assets:
            atext = _asset_text_repr(asset)
            atext_lower = atext.lower()

            # 1. 语义相关性（0~60分）
            if (seg.seg_id, asset.asset_id) in llm_scores:
                sem = round(llm_scores[(seg.seg_id, asset.asset_id)] * 0.60, 1)
            else:
                kw_hits = sum(1 for kw in seg.keywords if kw.lower() in atext_lower)
                ent_hits = sum(1 for ent in seg.entities if ent.lower() in atext_lower)
                jac = _bigram_jaccard(seg.clean_text, atext)
                sem = round(min(60.0, kw_hits * 16.0 + ent_hits * 20.0 + jac * 45.0), 1)

            # 2. 景别匹配（0~12分）：口述偏好特写/远景且画面景别一致时加分
            scale_sc = 12.0 if seg.preferred_scale == asset.shot_scale else 4.0

            # 3. 画面质量加权（0~25分）
            q_sc = round(asset.quality_score * 0.25, 1)

            # 4. 原声来源亲和度（若口述直接来自该条视频原声，给予 15 分强亲和加分）
            src_bonus = 15.0 if (seg.source_asset_id and seg.source_asset_id == asset.asset_id) else 0.0

            # 5. 模糊/抖动废片强惩罚
            blur_pen = 55.0 if asset.is_shaky_or_blurry else 0.0

            total = round(sem + scale_sc + q_sc + src_bonus - blur_pen, 1)
            exp = (
                f"语义 {sem} + 景别「{asset.shot_scale}」{scale_sc} + 画质 {q_sc}"
                + (f" + 原声同源 {src_bonus}" if src_bonus else "")
                + (f" - 废片惩罚 {blur_pen}" if blur_pen else "")
            )
            matrix[(seg.seg_id, asset.asset_id)] = CrossModalMatch(
                seg_id=seg.seg_id,
                asset_id=asset.asset_id,
                total_score=total,
                semantic_score=sem,
                scale_score=scale_sc,
                quality_score=q_sc,
                source_bonus=src_bonus,
                blur_penalty=blur_pen,
                explanation=exp,
            )

    return matrix
