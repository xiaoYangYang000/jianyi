from __future__ import annotations

from typing import Any

from core.adapters.base import AdapterInput, AdapterManifest, AdapterOutput, CapabilityAdapter
from core.models import EditAction

VISUAL_STYLE_CATALOG: dict[str, dict[str, Any]] = {
    "cinematic_teal": {
        "name": "电影青橙",
        "description": "暗部微冷青、高光微暖橙，适合雪山/城市夜景/大片旅拍",
        "recommended_j_cut": 0.35,
        "css_filter": "contrast(1.08) saturate(1.12) hue-rotate(-6deg)",
    },
    "film_warm": {
        "name": "胶片暖调",
        "description": "温暖琥珀色调与柔和反差，适合美食探店/日落/校园回忆",
        "recommended_j_cut": 0.3,
        "css_filter": "sepia(0.18) contrast(1.05) saturate(1.12) brightness(1.02)",
    },
    "docu_clean": {
        "name": "纪实清透",
        "description": "克制自然色彩与通透明度，适合人物口述与城市纪录片",
        "recommended_j_cut": 0.4,
        "css_filter": "contrast(1.04) saturate(0.95) brightness(1.02)",
    },
    "vintage_fade": {
        "name": "复古褪色",
        "description": "低对比度怀旧哑光胶片感，适合老街/咖啡馆/毕业纪念",
        "recommended_j_cut": 0.25,
        "css_filter": "sepia(0.28) contrast(0.92) brightness(1.04) saturate(0.85)",
    },
    "vivid_pop": {
        "name": "鲜艳通透",
        "description": "高饱和明亮视觉冲击，适合美食特写与晴天户外短片",
        "recommended_j_cut": 0.2,
        "css_filter": "contrast(1.1) saturate(1.28)",
    },
    "none": {
        "name": "原片自然",
        "description": "还原手机实拍真实色彩，不叠加额外调色滤镜",
        "recommended_j_cut": 0.0,
        "css_filter": "none",
    },
}


class StylePresetAdapter(CapabilityAdapter):
    """[P1 · 画面风格适配器] 借鉴 lemo-opuscar，提供 6 套电影/纪录片调色配方与 J-Cut 声画错位规则。"""

    def manifest(self) -> AdapterManifest:
        return AdapterManifest(
            adapter_id="visual_style.opuscar",
            name="电影画面风格与 J-Cut 适配器",
            category="visual_style",
            source_project="lemo-opuscar",
            version="1.0.0",
            requires_network=False,
            requires_node=False,
            timeout_sec=5.0,
            supported_presets=list(VISUAL_STYLE_CATALOG.keys()),
        )

    def health_check(self) -> tuple[bool, str]:
        return True, f"已加载 {len(VISUAL_STYLE_CATALOG)} 套画面风格预设（实时 CSS + FFmpeg 双端同步）"

    def _infer_style_id(self, req: AdapterInput) -> str:
        explicit = str(req.params.get("style_id") or req.params.get("preset") or "").strip()
        if explicit in VISUAL_STYLE_CATALOG:
            return explicit
        text = (req.user_intent or "") + " " + str(req.context_10d.get("07_project_settings", {}).get("theme", ""))
        if any(k in text for k in ("复古", "怀旧", "老街", "褪色")):
            return "vintage_fade"
        if any(k in text for k in ("胶片", "暖调", "温暖", "探店", "美食", "咖啡")):
            return "film_warm"
        if any(k in text for k in ("纪实", "纪录片", "自然", "清透")):
            return "docu_clean"
        if any(k in text for k in ("鲜艳", "高饱和", "明快")):
            return "vivid_pop"
        if any(k in text for k in ("原色", "还原", "取消调色")):
            return "none"
        return "cinematic_teal"

    def execute(self, req: AdapterInput) -> AdapterOutput:
        style_id = self._infer_style_id(req)
        info = VISUAL_STYLE_CATALOG[style_id]
        enable_j_cut = req.params.get("enable_j_cut", True)
        j_cut_sec = float(req.params.get("j_cut_sec", info["recommended_j_cut"] if enable_j_cut else 0.0))
        j_cut_sec = round(max(0.0, min(0.8, j_cut_sec)), 2)
        clip_id = str(req.params.get("clip_id") or "ALL")

        act = EditAction.create(
            "apply_style_preset",
            f"套用「{info['name']}」画面风格" + (f"并开启 {j_cut_sec}s J-Cut 声画错位" if j_cut_sec > 0 else ""),
            {"color_preset": style_id, "j_cut_sec": j_cut_sec, "clip_id": clip_id},
        )
        return AdapterOutput(
            ok=True,
            adapter_id=self.manifest().adapter_id,
            summary=f"已生成「{info['name']}」风格方案（{info['description']}）。",
            proposed_actions=[act.__dict__],
            diagnostics={
                "selected_style": style_id,
                "style_meta": info,
                "j_cut_sec": j_cut_sec,
                "catalog": VISUAL_STYLE_CATALOG,
            },
        )
