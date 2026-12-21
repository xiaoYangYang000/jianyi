from __future__ import annotations

import json
import re
import uuid
from typing import Any

from core.ai_client import AIConfig, chat_json
from core.models import FactCheckItem, NarrativeSegment, VALID_NARRATIVE_ROLES, VALID_SHOT_SCALES

# 常见口语口水词（单字语气词要求后接标点/空白防误伤实词；多字口头禅可直接剥离）
_FILLER_PATTERN = re.compile(
    r"(?:(?:^|[，,、\s])(?:嗯+|呃+|啊+)(?=[，,、\s]|$)|(?:^|[，,、\s])(?:就是说|然后的话|那个啥|怎么说呢|其实吧)[，,、\s]*)"
)

_INTRO_HINTS = ("来到", "今天", "周末", "第一站", "门头", "出发", "打卡", "刚到")
_OUTRO_HINTS = ("总结", "总体", "推荐", "下次", "值得", "收尾", "回程", "总体来说", "性价比")
_CLOSEUP_HINTS = ("特写", "一杯", "这杯", "拉花", "口感", "冰美式", "甜品", "菜品", "细节", "近看", "一口", "小票")
_WIDE_HINTS = ("门头", "全景", "环境", "街道", "老街", "广场", "外景", "海边", "日落", "校园", "建筑")
_CRITICAL_HINTS = ("有点贵", "踩雷", "一般", "太晃", "排队太久", "偏酸", "偏甜", "太吵", "糊了")


def clean_spoken_text(raw: str) -> str:
    """清理连续口水词与多余空白，保留用户真实个人风格。"""
    s = _FILLER_PATTERN.sub("", raw.strip())
    s = re.sub(r"[，,]{2,}", "，", s)
    s = re.sub(r"\s+", " ", s).strip(" ，,、")
    return s or raw.strip()


def _infer_role(text: str, idx: int, total: int) -> str:
    if idx == 0 and any(k in text for k in _INTRO_HINTS):
        return "intro"
    if idx == total - 1 and any(k in text for k in _OUTRO_HINTS):
        return "outro"
    if any(k in text for k in _CRITICAL_HINTS):
        return "comment"
    if idx == 0:
        return "intro"
    if idx == total - 1 and total >= 3:
        return "outro"
    return "highlight"


def _infer_preferred_scale(text: str, role: str) -> str:
    if any(k in text for k in _CLOSEUP_HINTS):
        return "特写"
    if any(k in text for k in _WIDE_HINTS) or role == "intro":
        return "远景"
    return "中景"


def _extract_keywords_and_entities(text: str) -> tuple[list[str], list[str]]:
    # 提取中文实词片段与价格/数字实体
    tokens = re.findall(r"[\u4e00-\u9fa5]{2,6}", text)
    stop = {"今天", "周末", "觉得", "感觉", "非常", "真的", "还是", "但是", "所以", "可以", "比较", "一下", "一个"}
    keywords: list[str] = []
    for t in tokens:
        if t not in stop and t not in keywords:
            keywords.append(t)
    entities = re.findall(r"(?:¥\s*)?\d+(?:\.\d+)?\s*(?:元|块|块钱)", text)
    for m in re.finditer(r"(?:在|去了|来到|这家)([\u4e00-\u9fa5A-Za-z0-9]{2,12}(?:咖啡|店|馆|街|书店|公园|博物馆|餐厅))", text):
        if m.group(1) not in entities:
            entities.append(m.group(1))
    return keywords[:8], entities


def _extract_facts_from_segments(segments: list[NarrativeSegment]) -> list[FactCheckItem]:
    """从结构化叙事段落中抽取客观事实核对卡（价格、店名/地点）。"""
    facts: list[FactCheckItem] = []
    seen: set[tuple[str, str]] = set()

    for seg in segments:
        text = seg.raw_text
        for m in re.finditer(r"(?:¥\s*)?(\d+(?:\.\d+)?)\s*(?:元|块|块钱|RMB)", text, re.IGNORECASE):
            val = f"{m.group(1)}元"
            if ("price", val) not in seen:
                seen.add(("price", val))
                facts.append(
                    FactCheckItem(
                        fact_id=f"fact_{uuid.uuid4().hex[:6]}",
                        category="price",
                        label="口述价格信息",
                        extracted_value=val,
                        source_seg_id=seg.seg_id,
                    )
                )

        for m in re.finditer(
            r"(?:在|去了|来到|这家)([\u4e00-\u9fa5A-Za-z0-9]{2,12}(?:咖啡|店|馆|街|书店|公园|博物馆|餐厅))",
            text,
        ):
            val = m.group(1)
            if ("place", val) not in seen:
                seen.add(("place", val))
                facts.append(
                    FactCheckItem(
                        fact_id=f"fact_{uuid.uuid4().hex[:6]}",
                        category="place",
                        label="地点 / 店名",
                        extracted_value=val,
                        source_seg_id=seg.seg_id,
                    )
                )
    return facts


def parse_narration_structure(
    raw_inputs: list[dict[str, str]],
    theme: str = "探店",
    ai_config: AIConfig | None = None,
) -> tuple[list[NarrativeSegment], list[FactCheckItem]]:
    """
    [P0-1] 口述语义解析与叙事结构提取：
    输入: [{"text": "...", "source_asset_id": "asset_01"(可选)}, ...]
    输出: (结构化 NarrativeSegment 列表, FactCheckItem 事实核对卡列表)
    优先调用大模型进行语义分段与角色标注；未配置 Key 时使用确定性中文叙事解析器。
    """
    non_empty = [x for x in raw_inputs if str(x.get("text", "")).strip()]
    if not non_empty:
        return [], []

    # 若输入是单条长文本，先按句号/换行拆句
    expanded: list[dict[str, str]] = []
    for item in non_empty:
        txt = str(item["text"]).strip()
        src = str(item.get("source_asset_id", ""))
        if len(non_empty) == 1 and len(txt) > 35:
            parts = [p.strip() for p in re.split(r"[。！？\n]+", txt) if p.strip()]
            for p in parts:
                expanded.append({"text": p, "source_asset_id": src})
        else:
            expanded.append({"text": txt, "source_asset_id": src})

    llm_parsed = _try_llm_parse_narration(expanded, theme, ai_config)
    if llm_parsed:
        segments, facts = llm_parsed
        # 规则核对卡补全，防止大模型漏抽价格
        offline_facts = _extract_facts_from_segments(segments)
        existing_keys = {(f.category, f.extracted_value) for f in facts}
        for of in offline_facts:
            if (of.category, of.extracted_value) not in existing_keys:
                facts.append(of)
        return segments, facts

    # 离线确定性叙事结构提取
    segments: list[NarrativeSegment] = []
    total = len(expanded)
    for idx, item in enumerate(expanded):
        raw = item["text"]
        clean = clean_spoken_text(raw)
        role = _infer_role(clean, idx, total)
        scale = _infer_preferred_scale(clean, role)
        sentiment = "critical" if any(k in clean for k in _CRITICAL_HINTS) else "positive"
        kws, ents = _extract_keywords_and_entities(clean)
        # 按中文平均语速 ~4.5 字/秒估算建议画面时长
        est_sec = max(2.2, min(5.5, round(len(clean) / 4.5 + 0.8, 1)))
        segments.append(
            NarrativeSegment(
                seg_id=f"seg_{idx + 1:02d}",
                raw_text=raw,
                clean_text=clean,
                role=role,
                sentiment=sentiment,
                keywords=kws,
                entities=ents,
                preferred_scale=scale,
                estimated_sec=est_sec,
                source_asset_id=item.get("source_asset_id", ""),
            )
        )

    return segments, _extract_facts_from_segments(segments)


def _try_llm_parse_narration(
    items: list[dict[str, str]],
    theme: str,
    ai_config: AIConfig | None,
) -> tuple[list[NarrativeSegment], list[FactCheckItem]] | None:
    system_prompt = (
        "你是短视频口述叙事解析器。把用户的口述列表解析为结构化 JSON：\n"
        '{"segments":[{"idx":0,"clean_text":"去除口水词后的自然字幕","role":"intro|highlight|comment|outro",'
        '"sentiment":"positive|neutral|critical","keywords":["关键词1","关键词2"],"entities":["实体"],'
        '"preferred_scale":"远景|中景|特写","estimated_sec":3.5}],'
        '"facts":[{"category":"place|price|dish|other","label":"中文标签","extracted_value":"原文值","seg_idx":0}]}。\n'
        "要求：严禁编造原文没有提到的价格和店名，保留用户真实个人语气。"
    )
    payload = {"theme": theme, "inputs": [{"idx": i, "text": x["text"]} for i, x in enumerate(items)]}
    res = chat_json(ai_config, system_prompt, json.dumps(payload, ensure_ascii=False))
    if not res or not isinstance(res.get("segments"), list):
        return None

    segments: list[NarrativeSegment] = []
    for pos, raw_s in enumerate(res["segments"]):
        orig_idx = int(raw_s.get("idx", pos))
        orig_item = items[orig_idx] if 0 <= orig_idx < len(items) else items[min(pos, len(items) - 1)]
        role = str(raw_s.get("role", "highlight"))
        if role not in VALID_NARRATIVE_ROLES:
            role = "highlight"
        scale = str(raw_s.get("preferred_scale", "中景"))
        if scale not in VALID_SHOT_SCALES:
            scale = "中景"
        segments.append(
            NarrativeSegment(
                seg_id=f"seg_{pos + 1:02d}",
                raw_text=orig_item["text"],
                clean_text=str(raw_s.get("clean_text", orig_item["text"])).strip(),
                role=role,
                sentiment=str(raw_s.get("sentiment", "positive")),
                keywords=[str(k) for k in raw_s.get("keywords", []) if str(k).strip()][:8],
                entities=[str(e) for e in raw_s.get("entities", []) if str(e).strip()],
                preferred_scale=scale,
                estimated_sec=max(2.0, min(6.0, float(raw_s.get("estimated_sec", 3.5)))),
                source_asset_id=orig_item.get("source_asset_id", ""),
            )
        )

    facts: list[FactCheckItem] = []
    for raw_f in res.get("facts", []):
        val = str(raw_f.get("extracted_value", "")).strip()
        if not val:
            continue
        s_idx = int(raw_f.get("seg_idx", 0))
        sid = segments[s_idx].seg_id if 0 <= s_idx < len(segments) else (segments[0].seg_id if segments else "")
        facts.append(
            FactCheckItem(
                fact_id=f"fact_{uuid.uuid4().hex[:6]}",
                category=str(raw_f.get("category", "other")),
                label=str(raw_f.get("label", "事实信息")),
                extracted_value=val,
                source_seg_id=sid,
            )
        )

    return (segments, facts) if segments else None
