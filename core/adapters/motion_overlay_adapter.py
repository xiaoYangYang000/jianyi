from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from core.adapters.base import (
    AdapterInput,
    AdapterManifest,
    AdapterOutput,
    CapabilityAdapter,
    GeneratedAssetArtifact,
)
from core.models import EditAction
from core.renderer import _load_cjk_font

MOTION_TITLE_STYLES: dict[str, dict[str, Any]] = {
    "cinema_reveal": {
        "name": "影院字距浮现",
        "kicker": "TRAVEL FILM · JIANYI",
        "accent": (96, 165, 250, 235),
        "bg_alpha": 115,
    },
    "minimal_slide": {
        "name": "极简上滑弹入",
        "kicker": "DAILY STORY",
        "accent": (255, 255, 255, 220),
        "bg_alpha": 95,
    },
    "magazine_split": {
        "name": "杂志分栏角标",
        "kicker": "EDITION 01",
        "accent": (245, 158, 11, 240),
        "bg_alpha": 145,
    },
    "film_timecode": {
        "name": "复古胶片时间戳",
        "kicker": "REC ● 00:00:01:12",
        "accent": (239, 68, 68, 240),
        "bg_alpha": 125,
    },
    "frosted_badge": {
        "name": "磨砂玻璃章节卡",
        "kicker": "CHAPTER 01",
        "accent": (167, 139, 250, 235),
        "bg_alpha": 155,
    },
}


class MotionOverlayAdapter(CapabilityAdapter):
    """[P2 · 动态花字特效适配器] 借鉴 vibe-motion，内置 5 套矢量动态标题与透明覆盖层模板。"""

    def manifest(self) -> AdapterManifest:
        return AdapterManifest(
            adapter_id="motion_effect.vibemotion",
            name="动态花字与矢量标题适配器",
            category="motion_effect",
            source_project="vibe-motion",
            version="1.0.0",
            requires_network=False,
            requires_node=False,
            timeout_sec=8.0,
            supported_presets=list(MOTION_TITLE_STYLES.keys()),
        )

    def health_check(self) -> tuple[bool, str]:
        return True, f"已加载 {len(MOTION_TITLE_STYLES)} 套动态花字标题模板"

    def execute(self, req: AdapterInput) -> AdapterOutput:
        style_id = str(req.params.get("effect_id") or req.params.get("preset") or "cinema_reveal").strip()
        if style_id not in MOTION_TITLE_STYLES:
            style_id = "cinema_reveal"
        style = MOTION_TITLE_STYLES[style_id]

        proj_title = str(req.context_10d.get("07_project_settings", {}).get("title") or "简忆短片")
        text = str(req.params.get("text") or proj_title).strip()[:20]
        aspect = str(req.context_10d.get("07_project_settings", {}).get("aspect_ratio") or "9:16")
        w, h = (1280, 720) if aspect == "16:9" else ((720, 720) if aspect == "1:1" else (720, 1280))

        artifacts: list[GeneratedAssetArtifact] = []
        if req.workspace_temp_dir:
            out_dir = Path(req.workspace_temp_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            out_png = out_dir / f"motion_{style_id}_{uuid.uuid4().hex[:6]}.png"
            self._render_title_card_png(w, h, text, style, out_png)
            artifacts.append(
                GeneratedAssetArtifact(
                    artifact_type="overlay_webm",
                    file_path=str(out_png),
                    duration_sec=2.6,
                    meta={"style_id": style_id, "text": text, "width": w, "height": h},
                )
            )

        timeline = req.context_10d.get("03_timeline_structure", {}).get("main_video_track", [])
        ui_state = req.context_10d.get("08_current_ui_state", {})
        playhead = float(ui_state.get("playhead_sec") or 0.0)
        # 若播放头在 0s 且首镜是手绘片头，则把动态花字精准叠加在紧随其后的首段实拍画面上
        start_sec = playhead
        if start_sec < 0.2 and len(timeline) >= 2:
            first_sub = str(timeline[0].get("subtitle_text") or "")
            first_dur = float(timeline[0].get("duration_sec") or 2.4)
            if first_dur <= 2.8 and ("手绘" in first_sub or first_sub == proj_title):
                start_sec = round(first_dur, 2)
        end_sec = round(start_sec + 3.2, 2)

        actions: list[dict[str, Any]] = [
            EditAction.create(
                "add_subtitle_item",
                f"在 {start_sec:.1f}s–{end_sec:.1f}s 叠加「{style['name']}」动态花字标题：{text}",
                {
                    "text": text,
                    "start_sec": start_sec,
                    "end_sec": end_sec,
                    "position": "top",
                    "style_preset": "motion_badge",
                    "font_size": "large",
                },
            ).__dict__
        ]

        return AdapterOutput(
            ok=True,
            adapter_id=self.manifest().adapter_id,
            summary=f"已生成「{style['name']}」动态标题覆盖层（文案：{text}）。",
            proposed_actions=actions,
            artifacts=artifacts,
            diagnostics={
                "style_id": style_id,
                "style_name": style["name"],
                "text": text,
                "available_styles": {k: v["name"] for k, v in MOTION_TITLE_STYLES.items()},
            },
        )

    @staticmethod
    def _render_title_card_png(width: int, height: int, text: str, style: dict[str, Any], out_path: Path) -> None:
        img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        kfont = _load_cjk_font(max(16, int(min(width, height) * 0.024)))
        mfont = _load_cjk_font(max(36, int(min(width, height) * 0.068)))

        kicker = str(style["kicker"])
        kbb = draw.textbbox((0, 0), kicker, font=kfont)
        mbb = draw.textbbox((0, 0), text, font=mfont)
        kw, kh = kbb[2] - kbb[0], kbb[3] - kbb[1]
        mw, mh = mbb[2] - mbb[0], mbb[3] - mbb[1]

        box_w = max(kw, mw) + 72
        box_h = kh + mh + 56
        cx, cy = width // 2, int(height * 0.34)
        x1, y1 = max(20, cx - box_w // 2), max(20, cy - box_h // 2)
        x2, y2 = min(width - 20, x1 + box_w), min(height - 20, y1 + box_h)

        draw.rounded_rectangle([x1, y1, x2, y2], radius=16, fill=(12, 16, 26, int(style["bg_alpha"])))
        draw.text((cx - kw // 2, y1 + 14), kicker, font=kfont, fill=style["accent"])
        draw.text((cx - mw // 2, y1 + 24 + kh), text, font=mfont, fill=(255, 255, 255, 250))
        draw.line([(cx - 80, y2 - 12), (cx + 80, y2 - 12)], fill=style["accent"], width=3)
        img.save(out_path, "PNG")
