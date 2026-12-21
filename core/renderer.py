from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from core.models import EDLProject, PipClip, SubtitleItem, TimelineClip

COLOR_PRESET_FILTERS: dict[str, str] = {
    "none": "",
    "cinematic_teal": "eq=contrast=1.08:saturation=1.12,colorbalance=rs=-0.04:gs=0.01:bs=0.05:rh=0.04:gh=0.01:bh=-0.03",
    "film_warm": "eq=contrast=1.05:saturation=1.10:brightness=0.02,colorbalance=rs=0.05:gs=0.02:bs=-0.04:rh=0.06:gh=0.02:bh=-0.05",
    "docu_clean": "eq=contrast=1.04:saturation=0.95:brightness=0.02",
    "vintage_fade": "eq=contrast=0.92:saturation=0.82:brightness=0.04,colorbalance=rs=0.06:gs=0.03:bs=-0.05",
    "vivid_pop": "eq=contrast=1.10:saturation=1.26",
}

XFADE_TRANSITION_MAP: dict[str, str] = {
    "fade": "fade",
    "fadeblack": "fadeblack",
    "slide": "slideleft",
}


def get_ffmpeg_executable() -> str:
    sys_ff = shutil.which("ffmpeg")
    if sys_ff:
        return sys_ff
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def has_audio_stream(video_path: str | Path) -> bool:
    proc = subprocess.run(
        [get_ffmpeg_executable(), "-hide_banner", "-i", str(video_path)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="ignore",
    )
    return "Audio:" in (proc.stderr or "")


def probe_media_duration(video_path: str | Path) -> float:
    proc = subprocess.run(
        [get_ffmpeg_executable(), "-hide_banner", "-i", str(video_path)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="ignore",
    )
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", proc.stderr or "")
    if not m:
        return 0.0
    return round(int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)), 3)


def extract_audio_for_asr(video_path: str | Path, out_audio_path: str | Path) -> Path | None:
    vpath = Path(video_path)
    if not has_audio_stream(vpath):
        return None
    out_file = Path(out_audio_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [get_ffmpeg_executable(), "-y", "-i", str(vpath), "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k", str(out_file)],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    return out_file if out_file.exists() and out_file.stat().st_size > 0 else None


def _load_cjk_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\simhei.ttf"):
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _render_overlay_png(
    width: int,
    height: int,
    subtitle_text: str,
    disclosure_text: str,
    out_path: Path,
    title_overlay: str = "",
    subtitle_style: dict[str, Any] | None = None,
) -> Path:
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    if disclosure_text:
        bfont = _load_cjk_font(max(16, int(min(width, height) * 0.026)))
        bb = draw.textbbox((0, 0), disclosure_text, font=bfont)
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        x2, y1 = width - 20, 20
        x1, y2 = x2 - tw - 28, y1 + th + 16
        draw.rounded_rectangle([x1, y1, x2, y2], radius=10, fill=(18, 22, 32, 145))
        draw.text((x1 + 14, y1 + 6), disclosure_text, font=bfont, fill=(235, 242, 255, 225))

    if title_overlay:
        t_size = max(32, int(min(width, height) * 0.068))
        tfont = _load_cjk_font(t_size)
        display_t = title_overlay.strip()[:16]
        bb = draw.textbbox((0, 0), display_t, font=tfont)
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        x1 = max(24, (width - tw) // 2 - 28)
        y1 = int(height * 0.24)
        x2 = min(width - 24, x1 + tw + 56)
        y2 = y1 + th + 30
        draw.rounded_rectangle([x1, y1, x2, y2], radius=16, fill=(10, 14, 22, 130))
        draw.text((x1 + 28, y1 + 12), display_t, font=tfont, fill=(255, 255, 255, 248))

    ss = subtitle_style or {}
    sub_visible = bool(ss.get("visible", True))
    if subtitle_text and sub_visible:
        preset = str(ss.get("preset", "clean_outline"))
        size_key = str(ss.get("font_size", "medium"))
        pos_key = str(ss.get("position", "bottom"))
        size_scale = 0.82 if size_key == "small" else (1.22 if size_key == "large" else 1.0)
        if preset == "cinema_thin":
            size_scale *= 0.88

        fsize = max(18, int(min(width, height) * 0.042 * size_scale))
        sfont = _load_cjk_font(fsize)
        max_chars = max(10, int((width - 80) / max(18, fsize)))
        raw_text = " ".join(list(subtitle_text)) if (preset == "cinema_thin" and len(subtitle_text) <= 14) else subtitle_text
        lines = [raw_text[i : i + max_chars] for i in range(0, len(raw_text), max_chars)]
        display = "\n".join(lines[:3])
        bb = draw.multiline_textbbox((0, 0), display, font=sfont, align="center", spacing=6)
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        bottom_margin = int(height * 0.14) if pos_key == "raised" else 40
        y2 = height - bottom_margin
        y1 = y2 - th - 24
        tx = max(16, (width - tw) // 2)

        if preset == "dark_pill":
            x1 = max(16, tx - 20)
            x2 = min(width - 16, x1 + tw + 40)
            draw.rounded_rectangle([x1, y1, x2, y2], radius=14, fill=(10, 14, 22, 178))
            draw.multiline_text((x1 + 20, y1 + 10), display, font=sfont, fill=(255, 255, 255, 250), align="center", spacing=6)
        elif preset == "warm_film":
            draw.multiline_text(
                (tx, y1 + 10), display, font=sfont, fill=(253, 224, 130, 255),
                align="center", spacing=6, stroke_width=max(2, fsize // 14), stroke_fill=(24, 18, 12, 235),
            )
        elif preset == "cinema_thin":
            draw.multiline_text((tx + 2, y1 + 12), display, font=sfont, fill=(0, 0, 0, 180), align="center", spacing=6)
            draw.multiline_text((tx, y1 + 10), display, font=sfont, fill=(248, 250, 252, 245), align="center", spacing=6)
        else:
            # clean_outline：极简白字黑描边（无黑底遮挡）
            draw.multiline_text(
                (tx, y1 + 10), display, font=sfont, fill=(255, 255, 255, 255),
                align="center", spacing=6, stroke_width=max(2, fsize // 12), stroke_fill=(15, 23, 42, 240),
            )

    img.save(out_path, "PNG")
    return out_path


def _make_even(n: int) -> int:
    return max(2, n - (n % 2))


def _resolve_dimensions(aspect_ratio: str, resolution: str, project: EDLProject | None = None) -> tuple[int, int]:
    res = str(resolution).lower().strip()
    if res == "source" and project is not None:
        short_edges: list[int] = []
        for clip in project.timeline:
            asset = project.get_asset(clip.asset_id)
            if asset and asset.width > 0 and asset.height > 0:
                short_edges.append(min(asset.width, asset.height))
        base = max(short_edges) if short_edges else 1080
        base = _make_even(max(720, min(2160, base)))
        long_edge = _make_even(int(round(base * 16.0 / 9.0)))
        if aspect_ratio == "16:9":
            return (long_edge, base)
        if aspect_ratio == "1:1":
            return (base, base)
        return (base, long_edge)

    if res in ("2k", "1440p"):
        if aspect_ratio == "16:9":
            return (2560, 1440)
        if aspect_ratio == "1:1":
            return (1440, 1440)
        return (1440, 2560)

    is_1080 = res == "1080p"
    if aspect_ratio == "16:9":
        return (1920, 1080) if is_1080 else (1280, 720)
    if aspect_ratio == "1:1":
        return (1080, 1080) if is_1080 else (720, 720)
    return (1080, 1920) if is_1080 else (720, 1280)


def _clip_cache_key(
    file_path: str,
    clip: TimelineClip,
    effective_color: str,
    disclosure_text: str,
    width: int,
    height: int,
    fps: int,
    use_audio: bool,
    fade_in_sec: float,
    fade_out_sec: float,
    subtitle_style: dict[str, Any] | None = None,
) -> str:
    p = Path(file_path)
    mtime = int(p.stat().st_mtime) if p.exists() else 0
    ss = subtitle_style or {}
    ss_tag = (
        f"{ss.get('preset','clean_outline')}:{ss.get('font_size','medium')}:{ss.get('position','bottom')}:{int(bool(ss.get('visible', True)))}"
        if clip.subtitle_text
        else "nosub"
    )
    raw = (
        f"v5|{p.resolve()}|{mtime}|{clip.in_sec:.2f}|{clip.out_sec:.2f}|{clip.speed:.2f}|{clip.volume:.2f}|"
        f"{clip.camera_motion}|{effective_color}|{clip.subtitle_text}|{ss_tag}|{clip.title_overlay}|{disclosure_text}|"
        f"{width}x{height}@{fps}|a={int(use_audio)}|fi={fade_in_sec:.2f}|fo={fade_out_sec:.2f}"
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _camera_motion_filter(motion: str, width: int, height: int, fps: int, eff_dur: float) -> str:
    """将结构化镜头语言运镜编译为平滑 FFmpeg 滤镜（使用 2x 超采样消除整数像素微抖，保持恒定帧率与流畅度）。"""
    m = (motion or "none").strip()
    if m == "none" or eff_dur <= 0.2:
        return ""
    total_frames = max(15, int(round(eff_dur * fps)))
    if m == "zoom_in_slow":
        hi_w, hi_h = _make_even(width * 2), _make_even(height * 2)
        return (
            f"scale={hi_w}:{hi_h},"
            f"zoompan=z='min(1.10,1+0.10*on/{total_frames})':d=1:"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={width}x{height}:fps={fps}"
        )
    if m == "zoom_out_slow":
        hi_w, hi_h = _make_even(width * 2), _make_even(height * 2)
        return (
            f"scale={hi_w}:{hi_h},"
            f"zoompan=z='max(1.0,1.10-0.10*on/{total_frames})':d=1:"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={width}x{height}:fps={fps}"
        )
    big_w = _make_even(int(round(width * 1.10)))
    big_h = _make_even(int(round(height * 1.10)))
    if m == "pan_left":
        return f"scale={big_w}:{big_h},crop={width}:{height}:x='(iw-ow)*(1-min(1,t/{eff_dur:.2f}))':y='(ih-oh)/2'"
    if m == "pan_right":
        return f"scale={big_w}:{big_h},crop={width}:{height}:x='(iw-ow)*min(1,t/{eff_dur:.2f})':y='(ih-oh)/2'"
    return ""


def render_edl_to_mp4(
    project: EDLProject,
    output_path: str | Path,
    fps: int = 30,
    keep_audio: bool = True,
    resolution: str = "720p",
    cache_dir: str | Path | None = None,
    bgm_path: str | Path | None = None,
) -> dict[str, Any]:
    """
    [阶段三升级 · B11/B12] FFmpeg 确定性多轨渲染引擎：
    1. 片段级 SHA-256 增量缓存（含画面风格调色、镜头微运镜、字幕与合规水印）；
    2. 真实镜头接缝转场（fade / fadeblack / slide → xfade + acrossfade）；
    3. 真实画中画轨（PipClip → overlay + enable='between(t,...)'）；
    4. BGM 人声自动闪避（sidechaincompress）；
    5. 导出后自动化成片质量自检门禁（qa_report）。
    """
    if not project.timeline:
        raise ValueError("EDL 时间线为空，无法渲染。")

    t0 = time.perf_counter()
    ffmpeg = get_ffmpeg_executable()
    out_file = Path(output_path).resolve()
    out_file.parent.mkdir(parents=True, exist_ok=True)
    width, height = _resolve_dimensions(project.aspect_ratio, resolution, project=project)

    segments: list[Path] = []
    seg_clips: list[TimelineClip] = []
    audio_kept = 0
    cache_hits = 0

    p_cache = Path(cache_dir).resolve() if cache_dir else None
    if p_cache:
        p_cache.mkdir(parents=True, exist_ok=True)

    has_seam_transitions = any(
        c.transition in XFADE_TRANSITION_MAP for c in project.timeline[:-1]
    )

    with tempfile.TemporaryDirectory(prefix="jianyi_render_") as tmp:
        tmp_dir = Path(tmp)
        total_clips = len(project.timeline)
        for idx, clip in enumerate(project.timeline):
            asset = project.get_asset(clip.asset_id)
            if not asset:
                continue
            use_audio = keep_audio and has_audio_stream(asset.file_path)
            if use_audio:
                audio_kept += 1

            effective_color = clip.color_preset or project.color_preset or "none"
            # 片头温和淡入与片尾电影感淡出；接缝转场交给 xfade 精确合成
            fade_in_sec = 0.30 if idx == 0 else 0.0
            fade_out_sec = 0.55 if idx == total_clips - 1 else 0.0

            if p_cache:
                ckey = _clip_cache_key(
                    asset.file_path,
                    clip,
                    effective_color,
                    project.ai_disclosure_text,
                    width,
                    height,
                    fps,
                    use_audio,
                    fade_in_sec,
                    fade_out_sec,
                    subtitle_style=project.subtitle_style,
                )
                seg_out = p_cache / f"clip_{ckey}.mp4"
                if seg_out.exists() and seg_out.stat().st_size > 1024:
                    cache_hits += 1
                    segments.append(seg_out)
                    seg_clips.append(clip)
                    continue
            else:
                seg_out = tmp_dir / f"seg_{idx:03d}.mp4"

            ov = _render_overlay_png(
                width,
                height,
                clip.subtitle_text,
                project.ai_disclosure_text,
                tmp_dir / f"ov_{idx:03d}.png",
                title_overlay=clip.title_overlay,
                subtitle_style=project.subtitle_style,
            )
            _render_clip(
                ffmpeg,
                Path(asset.file_path),
                ov,
                clip,
                effective_color,
                width,
                height,
                fps,
                use_audio,
                fade_in_sec,
                fade_out_sec,
                seg_out,
            )
            segments.append(seg_out)
            seg_clips.append(clip)

        if not segments:
            raise RuntimeError("没有可渲染的有效镜头片段。")

        # 阶段 A：主轨拼接（无转场走零重编码 concat 极速路径；有接缝转场走 xfade + acrossfade）
        main_merged = tmp_dir / "main_merged.mp4"
        transitions_applied = 0
        if has_seam_transitions and len(segments) >= 2:
            transitions_applied = _merge_with_xfade(
                ffmpeg, segments, seg_clips, main_merged, fps=fps, j_cut_sec=project.j_cut_sec
            )
        else:
            concat_txt = tmp_dir / "concat.txt"
            concat_txt.write_text("\n".join(f"file '{p.as_posix()}'" for p in segments), encoding="utf-8")
            subprocess.run(
                [
                    ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt),
                    "-c", "copy", "-movflags", "+faststart", str(main_merged),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )

        # 阶段 B：画中画轨（PiP）双层精确时间窗叠加
        active_pips = [p for p in (project.pip_clips or []) if project.get_asset(p.asset_id) is not None]
        pip_applied = 0
        if active_pips:
            pip_merged = tmp_dir / "pip_merged.mp4"
            pip_applied = _apply_pip_overlays(ffmpeg, project, main_merged, active_pips, width, height, pip_merged)
            current_master = pip_merged
        else:
            current_master = main_merged

        # 阶段 B2：独立可叠加多字幕轨精确时间窗烧录（支持跨镜头与顶/底/自由坐标多层叠加）
        sub_visible = bool((project.subtitle_style or {}).get("visible", True))
        active_subs = [s for s in (project.subtitles or []) if s.text.strip()] if sub_visible else []
        sub_overlays_applied = 0
        if active_subs:
            sub_merged = tmp_dir / "sub_merged.mp4"
            sub_overlays_applied = _apply_subtitle_overlays(
                ffmpeg, project, current_master, active_subs, width, height, tmp_dir, sub_merged
            )
            current_master = sub_merged

        # 阶段 C：可选 BGM 人声自动闪避混音
        bgm_file = Path(bgm_path).resolve() if bgm_path else None
        if bgm_file and bgm_file.exists():
            _mix_bgm_ducking(
                ffmpeg,
                current_master,
                bgm_file,
                out_file,
                bgm_volume=project.bgm_volume,
                ducking=project.bgm_ducking,
            )
            bgm_used = True
        else:
            shutil.copy2(current_master, out_file)
            bgm_used = False

    qa_report = _run_post_render_qa(out_file, project, width, height)

    return {
        "output_path": str(out_file),
        "version": project.version,
        "resolution": resolution,
        "width": width,
        "height": height,
        "aspect_ratio": project.aspect_ratio,
        "clip_count": len(segments),
        "cache_hits": cache_hits,
        "rendered_clips": len(segments) - cache_hits,
        "transitions_applied": transitions_applied,
        "pip_count_applied": pip_applied,
        "subtitle_tracks_applied": sub_overlays_applied,
        "color_preset": project.color_preset,
        "audio_preserved_clips": audio_kept,
        "bgm_ducking_applied": bgm_used,
        "expected_duration_sec": project.total_duration_sec,
        "actual_duration_sec": qa_report["actual_duration_sec"],
        "render_elapsed_sec": round(time.perf_counter() - t0, 2),
        "output_size_kb": round(out_file.stat().st_size / 1024.0, 1),
        "qa_report": qa_report,
    }


def _merge_with_xfade(
    ffmpeg: str,
    segments: list[Path],
    clips: list[TimelineClip],
    out_file: Path,
    fps: int = 30,
    j_cut_sec: float = 0.0,
) -> int:
    """使用 FFmpeg xfade + acrossfade 链式合成主轨接缝转场（严格对齐 fps 与 PTS 时间基，消除接缝卡帧）。"""
    durs = [max(0.25, probe_media_duration(p) or clips[i].effective_duration) for i, p in enumerate(segments)]
    inputs: list[str] = []
    for p in segments:
        inputs.extend(["-i", str(p)])

    v_filters: list[str] = []
    a_filters: list[str] = []
    for i in range(len(segments)):
        v_filters.append(f"[{i}:v]setpts=PTS-STARTPTS,fps={fps},settb=AVTB,format=yuv420p[vs{i}]")
        a_filters.append(f"[{i}:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,asetpts=PTS-STARTPTS[as{i}]")

    cur_v = "vs0"
    cur_a = "as0"
    acc_dur = durs[0]
    applied_count = 0

    for i in range(len(segments) - 1):
        c = clips[i]
        xf_name = XFADE_TRANSITION_MAP.get(c.transition, "")
        if xf_name:
            t_dur = min(
                max(0.2, float(c.transition_duration or 0.45)),
                max(0.15, durs[i] * 0.42),
                max(0.15, durs[i + 1] * 0.42),
            )
            applied_count += 1
        else:
            # 混合接缝中的硬切，用极短 0.02s 过渡保持单图链式拓扑一致
            xf_name = "fade"
            t_dur = 0.02

        offset = max(0.05, round(acc_dur - t_dur, 3))
        next_v = f"vx{i + 1}"
        next_a = f"ax{i + 1}"
        v_filters.append(
            f"[{cur_v}][vs{i + 1}]xfade=transition={xf_name}:duration={t_dur:.3f}:offset={offset:.3f}[{next_v}]"
        )
        a_dur = min(max(t_dur, t_dur + min(0.25, j_cut_sec * 0.5)), durs[i] * 0.45, durs[i + 1] * 0.45)
        a_filters.append(f"[{cur_a}][as{i + 1}]acrossfade=d={a_dur:.3f}:c1=tri:c2=tri[{next_a}]")
        cur_v, cur_a = next_v, next_a
        acc_dur = offset + durs[i + 1]

    fc = ";".join(v_filters + a_filters)
    cmd = [
        ffmpeg, "-y",
        *inputs,
        "-filter_complex", fc,
        "-map", f"[{cur_v}]",
        "-map", f"[{cur_a}]",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "128k",
        str(out_file),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    return applied_count


def _render_independent_subtitle_png(
    width: int,
    height: int,
    sub: SubtitleItem,
    global_style: dict[str, Any],
    out_path: Path,
) -> Path:
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    preset = sub.style_preset or str(global_style.get("preset", "clean_outline"))
    size_key = sub.font_size or str(global_style.get("font_size", "medium"))
    size_scale = 0.82 if size_key == "small" else (1.22 if size_key == "large" else 1.0)
    if preset == "cinema_thin":
        size_scale *= 0.88
    fsize = max(18, int(min(width, height) * 0.042 * size_scale))
    sfont = _load_cjk_font(fsize)
    max_chars = max(10, int((width - 80) / max(18, fsize)))
    raw_text = " ".join(list(sub.text)) if (preset == "cinema_thin" and len(sub.text) <= 14) else sub.text
    lines = [raw_text[i : i + max_chars] for i in range(0, len(raw_text), max_chars)]
    display = "\n".join(lines[:3])
    bb = draw.multiline_textbbox((0, 0), display, font=sfont, align="center", spacing=6)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]

    if sub.x is not None and sub.y is not None:
        cx = int(round(max(0.08, min(0.92, float(sub.x))) * width))
        cy = int(round(max(0.06, min(0.94, float(sub.y))) * height))
        tx = max(16, min(width - tw - 16, cx - tw // 2))
        ty = max(16, min(height - th - 16, cy - th // 2))
    elif sub.position == "top":
        tx = max(16, (width - tw) // 2)
        ty = int(height * 0.10)
    elif sub.position == "center":
        tx = max(16, (width - tw) // 2)
        ty = max(16, (height - th) // 2)
    else:
        tx = max(16, (width - tw) // 2)
        bottom_margin = int(height * 0.14) if global_style.get("position") == "raised" else 42
        ty = max(16, height - bottom_margin - th - 12)

    if preset == "motion_badge":
        # 影院级磨砂动态花字标题卡：顶部金蓝流光装饰条 + 英文副标 + 居中大字主标题
        kfont = _load_cjk_font(max(14, int(fsize * 0.42)))
        kicker = "TRAVEL FILM  ·  JIANYI"
        kbb = draw.textbbox((0, 0), kicker, font=kfont)
        kw, kh = kbb[2] - kbb[0], kbb[3] - kbb[1]
        box_w = max(tw, kw) + 84
        box_h = th + kh + 52
        bx1 = max(16, (width - box_w) // 2)
        by1 = max(24, int(height * 0.14))
        bx2 = min(width - 16, bx1 + box_w)
        by2 = min(height - 16, by1 + box_h)
        draw.rounded_rectangle([bx1, by1, bx2, by2], radius=18, fill=(10, 18, 36, 188), outline=(96, 165, 250, 235), width=3)
        # 顶部金色流光短条
        bar_w = max(72, box_w // 4)
        bar_x1 = (bx1 + bx2 - bar_w) // 2
        draw.rounded_rectangle([bar_x1, by1 + 10, bar_x1 + bar_w, by1 + 15], radius=3, fill=(250, 204, 21, 245))
        kx = (bx1 + bx2 - kw) // 2
        ky = by1 + 22
        draw.text((kx, ky), kicker, font=kfont, fill=(147, 197, 253, 240))
        mtx = (bx1 + bx2 - tw) // 2
        mty = ky + kh + 10
        draw.multiline_text((mtx + 2, mty + 2), display, font=sfont, fill=(0, 0, 0, 190), align="center", spacing=6)
        draw.multiline_text((mtx, mty), display, font=sfont, fill=(255, 255, 255, 255), align="center", spacing=6)
    elif preset == "dark_pill":
        x1 = max(12, tx - 20)
        y1 = max(12, ty - 10)
        x2 = min(width - 12, tx + tw + 20)
        y2 = min(height - 12, ty + th + 14)
        draw.rounded_rectangle([x1, y1, x2, y2], radius=14, fill=(10, 14, 22, 178))
        draw.multiline_text((tx, ty), display, font=sfont, fill=(255, 255, 255, 250), align="center", spacing=6)
    elif preset == "warm_film":
        draw.multiline_text(
            (tx, ty), display, font=sfont, fill=(253, 224, 130, 255),
            align="center", spacing=6, stroke_width=max(2, fsize // 14), stroke_fill=(24, 18, 12, 235),
        )
    elif preset == "cinema_thin":
        draw.multiline_text((tx + 2, ty + 2), display, font=sfont, fill=(0, 0, 0, 180), align="center", spacing=6)
        draw.multiline_text((tx, ty), display, font=sfont, fill=(248, 250, 252, 245), align="center", spacing=6)
    else:
        draw.multiline_text(
            (tx, ty), display, font=sfont, fill=(255, 255, 255, 255),
            align="center", spacing=6, stroke_width=max(2, fsize // 12), stroke_fill=(15, 23, 42, 240),
        )

    img.save(out_path, "PNG")
    return out_path


def _apply_subtitle_overlays(
    ffmpeg: str,
    project: EDLProject,
    base_video: Path,
    subs: list[SubtitleItem],
    width: int,
    height: int,
    tmp_dir: Path,
    out_file: Path,
) -> int:
    """将独立多字幕轨按精确时间窗 overlay 叠加到合成主视频，支持跨镜头与多层同屏。"""
    inputs: list[str] = ["-i", str(base_video)]
    filters: list[str] = ["[0:v]format=yuv420p[svbase]"]
    cur = "svbase"
    applied = 0
    g_style = project.subtitle_style or {}

    for idx, sub in enumerate(sorted(subs, key=lambda s: (s.track_index, s.start_sec))):
        png_path = _render_independent_subtitle_png(width, height, sub, g_style, tmp_dir / f"isub_{idx:03d}.png")
        in_idx = applied + 1
        out_lbl = f"svo{in_idx}"
        inputs.extend(["-i", str(png_path)])
        filters.append(
            f"[{cur}][{in_idx}:v]overlay=0:0:enable='between(t,{sub.start_sec:.2f},{sub.end_sec:.2f})':eof_action=repeat[{out_lbl}]"
        )
        cur = out_lbl
        applied += 1

    if applied == 0:
        shutil.copy2(base_video, out_file)
        return 0

    cmd = [
        ffmpeg, "-y",
        *inputs,
        "-filter_complex", ";".join(filters),
        "-map", f"[{cur}]",
        "-map", "0:a",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        "-c:a", "copy",
        str(out_file),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    return applied


def _pip_xy_expr(pip: PipClip, width: int, height: int) -> tuple[str, str]:
    if pip.x is not None and pip.y is not None:
        px = int(round(max(0.0, min(0.92, float(pip.x))) * width))
        py = int(round(max(0.0, min(0.92, float(pip.y))) * height))
        return f"'min(W-w,{px})'", f"'min(H-h,{py})'"
    margin = max(12, int(min(width, height) * 0.025))
    top_safe = max(margin, int(height * 0.065))
    bottom_safe = max(margin, int(height * 0.13))
    pos = (pip.position or "top-right").strip()
    if pos == "top-left":
        return str(margin), str(margin)
    if pos == "bottom-left":
        return str(margin), f"H-h-{bottom_safe}"
    if pos == "bottom-right":
        return f"W-w-{margin}", f"H-h-{bottom_safe}"
    if pos == "center":
        return "(W-w)/2", "(H-h)/2"
    return f"W-w-{margin}", str(top_safe)


def _apply_pip_overlays(
    ffmpeg: str,
    project: EDLProject,
    base_video: Path,
    pips: list[PipClip],
    width: int,
    height: int,
    out_file: Path,
) -> int:
    """将画中画轨（PipClip）按时间窗、位置与缩放比例确定性叠加到主视频。"""
    inputs: list[str] = ["-i", str(base_video)]
    filters: list[str] = ["[0:v]format=yuv420p[vbase]"]
    cur_label = "vbase"
    applied = 0

    ordered_pips = sorted(pips, key=lambda item: (item.z_index, item.track_index))
    for pip in ordered_pips:
        asset = project.get_asset(pip.asset_id)
        if not asset or not Path(asset.file_path).exists():
            continue
        in_idx = applied + 1
        raw_dur = max(0.2, pip.out_sec - pip.in_sec)
        spd = max(0.5, min(2.0, float(pip.speed or 1.0)))
        pts = round(1.0 / spd, 4)
        pip_w = _make_even(max(96, int(round(width * max(0.18, min(0.65, float(pip.scale or 0.34)))))))
        start_s = round(max(0.0, float(pip.timeline_start_sec)), 2)
        end_s = round(start_s + raw_dur / spd, 2)
        x_expr, y_expr = _pip_xy_expr(pip, width, height)

        inputs.extend(["-ss", f"{pip.in_sec:.2f}", "-t", f"{raw_dur:.2f}", "-i", str(asset.file_path)])
        p_label = f"pip{in_idx}"
        out_label = f"vo{in_idx}"
        filters.append(
            f"[{in_idx}:v]setpts={pts}*(PTS-STARTPTS)+{start_s:.2f}/TB,"
            f"scale={pip_w}:-2:force_original_aspect_ratio=decrease,"
            f"pad=iw+6:ih+6:3:3:color=#A78BFA,format=yuva420p[{p_label}]"
        )
        filters.append(
            f"[{cur_label}][{p_label}]overlay=x={x_expr}:y={y_expr}:"
            f"enable='between(t,{start_s:.2f},{end_s:.2f})':eof_action=pass:shortest=0[{out_label}]"
        )
        cur_label = out_label
        applied += 1

    if applied == 0:
        shutil.copy2(base_video, out_file)
        return 0

    fc = ";".join(filters)
    cmd = [
        ffmpeg, "-y",
        *inputs,
        "-filter_complex", fc,
        "-map", f"[{cur_label}]",
        "-map", "0:a",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        "-c:a", "copy",
        str(out_file),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    return applied


def _render_independent_subtitle_png(
    width: int,
    height: int,
    sub: SubtitleItem,
    global_style: dict[str, Any],
    out_path: Path,
) -> Path:
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    preset = sub.style_preset or str(global_style.get("preset", "clean_outline"))
    size_key = sub.font_size or str(global_style.get("font_size", "medium"))
    size_scale = 0.82 if size_key == "small" else (1.22 if size_key == "large" else 1.0)
    if preset == "cinema_thin":
        size_scale *= 0.88
    fsize = max(18, int(min(width, height) * 0.042 * size_scale))
    sfont = _load_cjk_font(fsize)
    max_chars = max(10, int((width - 80) / max(18, fsize)))
    raw_text = " ".join(list(sub.text)) if (preset == "cinema_thin" and len(sub.text) <= 14) else sub.text
    lines = [raw_text[i : i + max_chars] for i in range(0, len(raw_text), max_chars)]
    display = "\n".join(lines[:3])
    bb = draw.multiline_textbbox((0, 0), display, font=sfont, align="center", spacing=6)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]

    if sub.x is not None and sub.y is not None:
        cx = int(round(max(0.08, min(0.92, float(sub.x))) * width))
        cy = int(round(max(0.06, min(0.94, float(sub.y))) * height))
        tx = max(16, min(width - tw - 16, cx - tw // 2))
        ty = max(16, min(height - th - 16, cy - th // 2))
    elif sub.position == "top":
        tx = max(16, (width - tw) // 2)
        ty = int(height * 0.10)
    elif sub.position == "center":
        tx = max(16, (width - tw) // 2)
        ty = max(16, (height - th) // 2)
    else:
        tx = max(16, (width - tw) // 2)
        bottom_margin = int(height * 0.14) if global_style.get("position") == "raised" else 42
        ty = max(16, height - bottom_margin - th - 12)

    if preset == "motion_badge":
        # 影院级磨砂动态花字标题卡：顶部金蓝流光装饰条 + 英文副标 + 居中大字主标题
        kfont = _load_cjk_font(max(14, int(fsize * 0.42)))
        kicker = "TRAVEL FILM  ·  JIANYI"
        kbb = draw.textbbox((0, 0), kicker, font=kfont)
        kw, kh = kbb[2] - kbb[0], kbb[3] - kbb[1]
        box_w = max(tw, kw) + 84
        box_h = th + kh + 52
        bx1 = max(16, (width - box_w) // 2)
        by1 = max(24, int(height * 0.14))
        bx2 = min(width - 16, bx1 + box_w)
        by2 = min(height - 16, by1 + box_h)
        draw.rounded_rectangle([bx1, by1, bx2, by2], radius=18, fill=(10, 18, 36, 188), outline=(96, 165, 250, 235), width=3)
        # 顶部金色流光短条
        bar_w = max(72, box_w // 4)
        bar_x1 = (bx1 + bx2 - bar_w) // 2
        draw.rounded_rectangle([bar_x1, by1 + 10, bar_x1 + bar_w, by1 + 15], radius=3, fill=(250, 204, 21, 245))
        kx = (bx1 + bx2 - kw) // 2
        ky = by1 + 22
        draw.text((kx, ky), kicker, font=kfont, fill=(147, 197, 253, 240))
        mtx = (bx1 + bx2 - tw) // 2
        mty = ky + kh + 10
        draw.multiline_text((mtx + 2, mty + 2), display, font=sfont, fill=(0, 0, 0, 190), align="center", spacing=6)
        draw.multiline_text((mtx, mty), display, font=sfont, fill=(255, 255, 255, 255), align="center", spacing=6)
    elif preset == "dark_pill":
        x1 = max(12, tx - 20)
        y1 = max(12, ty - 10)
        x2 = min(width - 12, tx + tw + 20)
        y2 = min(height - 12, ty + th + 14)
        draw.rounded_rectangle([x1, y1, x2, y2], radius=14, fill=(10, 14, 22, 178))
        draw.multiline_text((tx, ty), display, font=sfont, fill=(255, 255, 255, 250), align="center", spacing=6)
    elif preset == "warm_film":
        draw.multiline_text(
            (tx, ty), display, font=sfont, fill=(253, 224, 130, 255),
            align="center", spacing=6, stroke_width=max(2, fsize // 14), stroke_fill=(24, 18, 12, 235),
        )
    elif preset == "cinema_thin":
        draw.multiline_text((tx + 2, ty + 2), display, font=sfont, fill=(0, 0, 0, 180), align="center", spacing=6)
        draw.multiline_text((tx, ty), display, font=sfont, fill=(248, 250, 252, 245), align="center", spacing=6)
    else:
        draw.multiline_text(
            (tx, ty), display, font=sfont, fill=(255, 255, 255, 255),
            align="center", spacing=6, stroke_width=max(2, fsize // 12), stroke_fill=(15, 23, 42, 240),
        )

    img.save(out_path, "PNG")
    return out_path


def _apply_subtitle_overlays(
    ffmpeg: str,
    project: EDLProject,
    base_video: Path,
    subs: list[SubtitleItem],
    width: int,
    height: int,
    tmp_dir: Path,
    out_file: Path,
) -> int:
    """将独立多字幕轨按精确时间窗 overlay 叠加到合成主视频，支持跨镜头与多层同屏。"""
    inputs: list[str] = ["-i", str(base_video)]
    filters: list[str] = ["[0:v]format=yuv420p[svbase]"]
    cur = "svbase"
    applied = 0
    g_style = project.subtitle_style or {}

    for idx, sub in enumerate(sorted(subs, key=lambda s: (s.track_index, s.start_sec))):
        png_path = _render_independent_subtitle_png(width, height, sub, g_style, tmp_dir / f"isub_{idx:03d}.png")
        in_idx = applied + 1
        out_lbl = f"svo{in_idx}"
        inputs.extend(["-i", str(png_path)])
        filters.append(
            f"[{cur}][{in_idx}:v]overlay=0:0:enable='between(t,{sub.start_sec:.2f},{sub.end_sec:.2f})':eof_action=repeat[{out_lbl}]"
        )
        cur = out_lbl
        applied += 1

    if applied == 0:
        shutil.copy2(base_video, out_file)
        return 0

    cmd = [
        ffmpeg, "-y",
        *inputs,
        "-filter_complex", ";".join(filters),
        "-map", f"[{cur}]",
        "-map", "0:a",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        "-c:a", "copy",
        str(out_file),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    return applied


def _mix_bgm_ducking(
    ffmpeg: str,
    video_in: Path,
    bgm_in: Path,
    out_file: Path,
    bgm_volume: float = 0.35,
    ducking: bool = True,
) -> None:
    vol = max(0.05, min(0.85, float(bgm_volume)))
    if ducking:
        fc = (
            f"[1:a]volume={vol:.2f}[bgm_low];"
            "[bgm_low][0:a]sidechaincompress=threshold=0.04:ratio=6:attack=40:release=350[bgm_duck];"
            "[0:a][bgm_duck]amix=inputs=2:duration=first:dropout_transition=2[aout]"
        )
    else:
        fc = f"[1:a]volume={vol:.2f}[bgm_low];[0:a][bgm_low]amix=inputs=2:duration=first:dropout_transition=2[aout]"

    subprocess.run(
        [
            ffmpeg, "-y", "-i", str(video_in), "-stream_loop", "-1", "-i", str(bgm_in),
            "-filter_complex", fc, "-map", "0:v", "-map", "[aout]",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", "-shortest", str(out_file),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )


def _render_clip(
    ffmpeg: str,
    input_video: Path,
    overlay_png: Path,
    clip: TimelineClip,
    effective_color: str,
    width: int,
    height: int,
    fps: int,
    use_audio: bool,
    fade_in_sec: float,
    fade_out_sec: float,
    out_path: Path,
) -> None:
    dur = max(0.2, clip.out_sec - clip.in_sec)
    spd = max(0.5, min(2.0, float(clip.speed)))
    eff_dur = max(0.2, dur / spd)
    pts = round(1.0 / spd, 4)

    color_expr = COLOR_PRESET_FILTERS.get(effective_color or "none", "")
    color_chain = f",{color_expr}" if color_expr else ""

    motion_expr = _camera_motion_filter(clip.camera_motion, width, height, fps, eff_dur)
    motion_chain = f",{motion_expr}" if motion_expr else ""

    fade_parts: list[str] = []
    if fade_in_sec > 0 and eff_dur > fade_in_sec + 0.1:
        fade_parts.append(f"fade=t=in:st=0:d={fade_in_sec:.2f}")
    if fade_out_sec > 0 and eff_dur > fade_out_sec + 0.1:
        st_out = max(0.0, eff_dur - fade_out_sec)
        fade_parts.append(f"fade=t=out:st={st_out:.2f}:d={fade_out_sec:.2f}")
    fade_chain = ("," + ",".join(fade_parts)) if fade_parts else ""

    v_filter = (
        f"[0:v]setpts={pts}*(PTS-STARTPTS),"
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,"
        f"setsar=1{motion_chain}{color_chain},fps={fps},format=yuv420p[base];"
        f"[base][1:v]overlay=0:0:format=auto{fade_chain},format=yuv420p[vout]"
    )

    if use_audio:
        vol = max(0.0, min(2.0, float(clip.volume)))
        afade_parts: list[str] = []
        if fade_in_sec > 0 and eff_dur > fade_in_sec + 0.1:
            afade_parts.append(f"afade=t=in:st=0:d={min(0.25, fade_in_sec):.2f}")
        if fade_out_sec > 0 and eff_dur > fade_out_sec + 0.1:
            st_aout = max(0.0, eff_dur - fade_out_sec)
            afade_parts.append(f"afade=t=out:st={st_aout:.2f}:d={fade_out_sec:.2f}")
        afade_chain = ("," + ",".join(afade_parts)) if afade_parts else ""
        fc = f"{v_filter};[0:a]atempo={spd:.3f},volume={vol:.2f},aresample=44100{afade_chain}[aout]"
        cmd = [
            ffmpeg, "-y", "-ss", f"{clip.in_sec:.2f}", "-t", f"{dur:.2f}",
            "-i", str(input_video), "-i", str(overlay_png),
            "-filter_complex", fc, "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "128k", "-shortest", str(out_path),
        ]
    else:
        cmd = [
            ffmpeg, "-y", "-ss", f"{clip.in_sec:.2f}", "-t", f"{dur:.2f}",
            "-i", str(input_video), "-i", str(overlay_png),
            "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
            "-filter_complex", v_filter, "-map", "[vout]", "-map", "2:a",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "128k", "-shortest", str(out_path),
        ]

    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def _run_post_render_qa(out_file: Path, project: EDLProject, target_w: int, target_h: int) -> dict[str, Any]:
    """
    [导出后成片质量自检门禁] 借鉴 OpenMontage Self-Review 思路：
    自动校验文件完整性、音画流、实际分辨率、时长对齐、多点防黑屏抽帧与事实核对卡确认状态。
    """
    actual_dur = probe_media_duration(out_file)
    audio_ok = has_audio_stream(out_file)
    black_warnings: list[str] = []
    actual_w, actual_h = 0, 0
    video_ok = False

    cap = cv2.VideoCapture(str(out_file))
    if cap.isOpened():
        actual_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        actual_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        video_ok = actual_w > 0 and actual_h > 0 and total_f > 0
        if total_f > 6:
            for ratio in (0.18, 0.5, 0.82):
                f_idx = max(1, min(total_f - 2, int(total_f * ratio)))
                cap.set(cv2.CAP_PROP_POS_FRAMES, f_idx)
                ok_f, frame = cap.read()
                if ok_f and frame is not None:
                    mean_luma = float(np.mean(frame))
                    if mean_luma < 4.0:
                        black_warnings.append(f"约 {int(ratio * 100)}% 处检测到疑似纯黑画面")
        cap.release()

    unconfirmed_facts = [f.label for f in (project.fact_checks or []) if not f.confirmed]
    passed = video_ok and actual_dur > 0.2 and not black_warnings
    return {
        "passed": passed,
        "video_stream_ok": video_ok,
        "audio_stream_ok": audio_ok,
        "actual_resolution": f"{actual_w}x{actual_h}",
        "resolution_matched": (actual_w == target_w and actual_h == target_h),
        "actual_duration_sec": round(actual_dur, 2),
        "black_frame_warnings": black_warnings,
        "unconfirmed_facts_count": len(unconfirmed_facts),
        "unconfirmed_facts": unconfirmed_facts,
    }
