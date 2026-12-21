from __future__ import annotations

import subprocess
import tempfile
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
from core.renderer import _load_cjk_font, get_ffmpeg_executable

DOODLE_ART_STYLES: dict[str, dict[str, Any]] = {
    "marker_travel": {
        "name": "马克笔旅行手账",
        "bg": (250, 246, 238),
        "ink": (41, 37, 36),
        "accent": (217, 95, 43),
        "sub": (120, 113, 108),
        "subtitle": "TRAVEL SKETCH · JIANYI",
    },
    "cafe_doodle": {
        "name": "探店美食涂鸦卡",
        "bg": (252, 247, 240),
        "ink": (56, 40, 32),
        "accent": (180, 83, 9),
        "sub": (132, 104, 88),
        "subtitle": "TASTE DIARY · JIANYI",
    },
    "polaroid_film": {
        "name": "复古胶片拍立得",
        "bg": (24, 26, 32),
        "ink": (248, 250, 252),
        "accent": (245, 158, 11),
        "sub": (148, 163, 184),
        "subtitle": "INSTANT MEMORY · 35MM",
    },
    "kraft_chapter": {
        "name": "极简牛皮纸章节卡",
        "bg": (239, 229, 214),
        "ink": (38, 33, 28),
        "accent": (185, 28, 28),
        "sub": (110, 96, 82),
        "subtitle": "CHAPTER CARD · JIANYI",
    },
}


def _draw_progressive_polyline(
    draw: ImageDraw.ImageDraw,
    pts: list[tuple[int, int]],
    progress: float,
    color: tuple[int, int, int],
    width: int = 5,
) -> None:
    if progress <= 0 or len(pts) < 2:
        return
    segs = len(pts) - 1
    scaled = min(1.0, max(0.0, progress)) * segs
    full = int(scaled)
    rem = scaled - full
    for i in range(min(full, segs)):
        draw.line([pts[i], pts[i + 1]], fill=color, width=width)
    if full < segs and rem > 0.01:
        x1, y1 = pts[full]
        x2, y2 = pts[full + 1]
        xm = int(x1 + (x2 - x1) * rem)
        ym = int(y1 + (y2 - y1) * rem)
        draw.line([(x1, y1), (xm, ym)], fill=color, width=width)


def render_doodle_chapter_mp4(
    out_mp4: Path,
    title_text: str,
    style_id: str = "marker_travel",
    aspect_ratio: str = "9:16",
    duration_sec: float = 2.4,
    fps: int = 30,
) -> Path:
    """
    [借鉴 anidoodle 代码逐帧手绘思想] 纯本地 PIL + FFmpeg 2 秒生成手绘动画章节片头 MP4
    （含手绘线条渐显动画、手写标题浮现与静音立体声音轨，100% 兼容主轨拼接与转场）。
    """
    style = DOODLE_ART_STYLES.get(style_id, DOODLE_ART_STYLES["marker_travel"])
    w, h = (1280, 720) if aspect_ratio == "16:9" else ((720, 720) if aspect_ratio == "1:1" else (720, 1280))
    total_frames = max(25, int(round(duration_sec * fps)))
    cx, cy = w // 2, int(h * 0.44)

    tfont = _load_cjk_font(max(34, int(min(w, h) * 0.064)))
    sfont = _load_cjk_font(max(16, int(min(w, h) * 0.026)))
    display_title = (title_text or "简忆手账").strip()[:16]

    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="jianyi_doodle_") as tmp:
        tmp_dir = Path(tmp)
        for fi in range(total_frames):
            p = fi / max(1, total_frames - 1)
            img = Image.new("RGB", (w, h), style["bg"])
            draw = ImageDraw.Draw(img)

            # 点阵手账背景装饰
            if style_id in ("marker_travel", "cafe_doodle"):
                dot_step = 28
                for gx in range(20, w, dot_step):
                    for gy in range(20, h, dot_step):
                        draw.ellipse([gx, gy, gx + 2, gy + 2], fill=(212, 204, 192))
            elif style_id == "polaroid_film":
                # 拍立得白框
                pw = int(min(w, h) * 0.72)
                ph = int(pw * 1.15)
                px1, py1 = cx - pw // 2, int(h * 0.5) - ph // 2
                draw.rounded_rectangle([px1, py1, px1 + pw, py1 + ph], radius=14, fill=(252, 252, 250))
                draw.rectangle([px1 + 24, py1 + 24, px1 + pw - 24, py1 + int(ph * 0.72)], fill=(38, 45, 60))
            elif style_id == "kraft_chapter":
                m = 36
                draw.rectangle([m, m, w - m, h - m], outline=style["ink"], width=3)
                draw.rectangle([m + 10, m + 10, w - m - 10, h - m - 10], outline=style["sub"], width=1)

            # 逐帧手绘插画图形（前 55% 进度完成线条绘制）
            draw_p = min(1.0, p / 0.55)
            scale_u = int(min(w, h) * 0.22)
            if style_id == "cafe_doodle":
                # 手绘咖啡杯 + 袅袅热气
                cup = [
                    (cx - scale_u, cy - scale_u // 3),
                    (cx - int(scale_u * 0.75), cy + scale_u // 2),
                    (cx + int(scale_u * 0.75), cy + scale_u // 2),
                    (cx + scale_u, cy - scale_u // 3),
                    (cx - scale_u, cy - scale_u // 3),
                ]
                _draw_progressive_polyline(draw, cup, draw_p, style["accent"], width=6)
                if draw_p > 0.55:
                    steam_p = (draw_p - 0.55) / 0.45
                    _draw_progressive_polyline(
                        draw,
                        [(cx - 28, cy - scale_u // 2), (cx - 18, cy - scale_u), (cx - 30, cy - int(scale_u * 1.3))],
                        steam_p,
                        style["ink"],
                        width=4,
                    )
                    _draw_progressive_polyline(
                        draw,
                        [(cx + 22, cy - scale_u // 2), (cx + 32, cy - scale_u), (cx + 18, cy - int(scale_u * 1.3))],
                        steam_p,
                        style["ink"],
                        width=4,
                    )
            else:
                # 经典旅行雪山手绘折线 + 太阳
                mountain = [
                    (cx - int(scale_u * 1.4), cy + scale_u // 2),
                    (cx - int(scale_u * 0.55), cy - int(scale_u * 0.55)),
                    (cx - int(scale_u * 0.05), cy + int(scale_u * 0.05)),
                    (cx + int(scale_u * 0.52), cy - int(scale_u * 0.85)),
                    (cx + int(scale_u * 1.4), cy + scale_u // 2),
                ]
                _draw_progressive_polyline(draw, mountain, draw_p, style["accent"], width=6)
                if draw_p > 0.65:
                    r = int(scale_u * 0.22 * min(1.0, (draw_p - 0.65) / 0.35))
                    sx, sy = cx + int(scale_u * 1.05), cy - int(scale_u * 0.85)
                    draw.ellipse([sx - r, sy - r, sx + r, sy + r], outline=(245, 158, 11), width=5)

            # 手绘波浪下划线 + 标题浮现
            if p >= 0.32:
                text_p = min(1.0, (p - 0.32) / 0.32)
                bb = draw.textbbox((0, 0), display_title, font=tfont)
                tw, th = bb[2] - bb[0], bb[3] - bb[1]
                ty = cy + int(scale_u * 0.88) + int((1.0 - text_p) * 18)
                t_color = (41, 37, 36) if style_id == "polaroid_film" else style["ink"]
                draw.text((cx - tw // 2, ty), display_title, font=tfont, fill=t_color)

                line_half = int((tw // 2 + 24) * text_p)
                draw.line(
                    [(cx - line_half, ty + th + 14), (cx + line_half, ty + th + 14)],
                    fill=style["accent"],
                    width=4,
                )

                sub_txt = str(style["subtitle"])
                sbb = draw.textbbox((0, 0), sub_txt, font=sfont)
                sw = sbb[2] - sbb[0]
                draw.text((cx - sw // 2, ty + th + 28), sub_txt, font=sfont, fill=style["sub"])

            img.save(tmp_dir / f"f_{fi:04d}.png", "PNG")

        cmd = [
            get_ffmpeg_executable(), "-y",
            "-framerate", str(fps),
            "-i", str(tmp_dir / "f_%04d.png"),
            "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
            "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "128k",
            "-shortest", str(out_mp4),
        ]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    return out_mp4


class DoodleCardAdapter(CapabilityAdapter):
    """[P2 · 手绘艺术表现适配器] 借鉴 anidoodle，2 秒纯本地生成 4 套手绘动画章节片头 MP4。"""

    def manifest(self) -> AdapterManifest:
        return AdapterManifest(
            adapter_id="art_expression.anidoodle",
            name="手绘趣味片头与章节卡生成器",
            category="art_expression",
            source_project="anidoodle",
            version="1.0.0",
            requires_network=False,
            requires_node=False,
            timeout_sec=18.0,
            supported_presets=list(DOODLE_ART_STYLES.keys()),
        )

    def health_check(self) -> tuple[bool, str]:
        ff = get_ffmpeg_executable()
        return (bool(ff), f"PIL + FFmpeg 手绘渲染就绪（{len(DOODLE_ART_STYLES)} 套艺术风格）" if ff else "缺少 FFmpeg")

    def _infer_style(self, req: AdapterInput) -> str:
        explicit = str(req.params.get("art_style") or req.params.get("preset") or "").strip()
        if explicit in DOODLE_ART_STYLES:
            return explicit
        text = (req.user_intent or "") + " " + str(req.context_10d.get("07_project_settings", {}).get("theme", ""))
        if any(k in text for k in ("咖啡", "探店", "美食", "甜品")):
            return "cafe_doodle"
        if any(k in text for k in ("拍立得", "胶片", "复古")):
            return "polaroid_film"
        if any(k in text for k in ("牛皮纸", "章节", "手写")):
            return "kraft_chapter"
        return "marker_travel"

    def execute(self, req: AdapterInput) -> AdapterOutput:
        style_id = self._infer_style(req)
        style = DOODLE_ART_STYLES[style_id]
        settings = req.context_10d.get("07_project_settings", {})
        aspect = str(settings.get("aspect_ratio") or "9:16")
        title = str(req.params.get("prompt_text") or req.params.get("title") or settings.get("title") or "简忆手账").strip()
        dur = round(max(1.5, min(4.0, float(req.params.get("duration_sec", 2.4)))), 2)

        out_dir = Path(req.workspace_temp_dir) if req.workspace_temp_dir else Path(tempfile.gettempdir()) / "jianyi_doodle_cards"
        out_mp4 = out_dir / f"doodle_{style_id}_{uuid.uuid4().hex[:6]}.mp4"
        render_doodle_chapter_mp4(out_mp4, title, style_id=style_id, aspect_ratio=aspect, duration_sec=dur)

        artifact = GeneratedAssetArtifact(
            artifact_type="video_clip",
            file_path=str(out_mp4),
            duration_sec=dur,
            meta={
                "style_id": style_id,
                "style_name": style["name"],
                "title": title,
                "insert_index": int(req.params.get("insert_index", 0)),
                "filename": f"手绘片头_{title[:10]}.mp4",
            },
        )
        return AdapterOutput(
            ok=True,
            adapter_id=self.manifest().adapter_id,
            summary=f"已生成 {dur}s「{style['name']}」手绘动画章节卡（标题：{title}），可直接插入片头！",
            artifacts=[artifact],
            diagnostics={
                "style_id": style_id,
                "style_name": style["name"],
                "duration_sec": dur,
                "available_styles": {k: v["name"] for k, v in DOODLE_ART_STYLES.items()},
            },
        )
