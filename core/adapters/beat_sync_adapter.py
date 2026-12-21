from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import numpy as np

from core.adapters.base import AdapterInput, AdapterManifest, AdapterOutput, CapabilityAdapter
from core.models import EditAction
from core.renderer import get_ffmpeg_executable

BEAT_PRESETS: dict[str, dict[str, Any]] = {
    "travel_chill": {"label": "舒缓旅拍节奏 (100 BPM)", "bpm": 100, "bars_per_cut": 4},
    "story_natural": {"label": "自然叙事节奏 (116 BPM)", "bpm": 116, "bars_per_cut": 4},
    "vlog_upbeat": {"label": "动感卡点节奏 (124 BPM)", "bpm": 124, "bars_per_cut": 4},
    "hype_fast": {"label": "高燃快切节奏 (132 BPM)", "bpm": 132, "bars_per_cut": 2},
}


def _extract_mono_pcm(media_path: str | Path, sample_rate: int = 11025, max_sec: float = 90.0) -> np.ndarray:
    """使用 FFmpeg 轻量解码音频为单声道 float32 波形（纯 numpy，零重型音频库依赖）。"""
    p = Path(media_path)
    if not p.exists():
        return np.array([], dtype=np.float32)
    cmd = [
        get_ffmpeg_executable(),
        "-v", "error",
        "-t", f"{max_sec:.1f}",
        "-i", str(p),
        "-vn", "-ac", "1", "-ar", str(sample_rate),
        "-f", "f32le", "pipe:1",
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0 or not proc.stdout:
        return np.array([], dtype=np.float32)
    return np.frombuffer(proc.stdout, dtype=np.float32)


def detect_audio_beats(
    audio_path: str | Path,
    sensitivity: float = 0.6,
    min_gap_sec: float = 0.42,
) -> tuple[list[float], float]:
    """
    [借鉴 pdoom-video 节奏分析思想] 基于短时能量包络差分（Onset Strength）检测 BGM 鼓点时刻与估算 BPM。
    """
    sr = 11025
    samples = _extract_mono_pcm(audio_path, sample_rate=sr)
    if samples.size < sr // 2:
        return [], 0.0

    hop = 256
    n_frames = len(samples) // hop
    if n_frames < 8:
        return [], 0.0

    frames = samples[: n_frames * hop].reshape(n_frames, hop)
    rms = np.sqrt(np.mean(frames * frames, axis=1) + 1e-10)
    # 一阶正差分捕捉瞬态鼓点冲击
    flux = np.maximum(0.0, np.diff(rms, prepend=rms[0]))
    if float(np.max(flux)) <= 1e-6:
        return [], 0.0

    flux_norm = flux / float(np.max(flux))
    # 自适应局部均值阈值
    win = max(5, int(0.6 * sr / hop))
    kernel = np.ones(win, dtype=np.float32) / win
    local_mean = np.convolve(flux_norm, kernel, mode="same")
    thresh_scale = max(1.15, 2.1 - float(sensitivity) * 1.1)

    beats: list[float] = []
    min_gap_frames = max(2, int(min_gap_sec * sr / hop))
    last_idx = -min_gap_frames

    for i in range(1, n_frames - 1):
        if i - last_idx < min_gap_frames:
            continue
        if (
            flux_norm[i] > flux_norm[i - 1]
            and flux_norm[i] >= flux_norm[i + 1]
            and flux_norm[i] > max(0.18, local_mean[i] * thresh_scale)
        ):
            beats.append(round(i * hop / sr, 3))
            last_idx = i

    if len(beats) >= 3:
        diffs = np.diff(beats)
        valid_d = diffs[(diffs >= 0.3) & (diffs <= 1.5)]
        med = float(np.median(valid_d)) if valid_d.size else 0.5
        est_bpm = round(max(70.0, min(175.0, 60.0 / max(0.25, med))), 1)
    else:
        est_bpm = 120.0

    return beats, est_bpm


def generate_virtual_beat_grid(total_dur: float, bpm: float = 120.0) -> list[float]:
    """无自定义 BGM 时的黄金节拍网格兜底（支持 100/116/124/132 BPM 预设）。"""
    step = 60.0 / max(70.0, min(170.0, bpm))
    beats: list[float] = []
    t = step
    limit = max(total_dur + 4.0, 12.0)
    while t <= limit:
        beats.append(round(t, 3))
        t += step
    return beats


class BeatSyncAdapter(CapabilityAdapter):
    """[P0 · 音频节奏适配器] 借鉴 pdoom-video，实现 BGM 鼓点检测、无 BGM 降级与主轨切点吸附。"""

    def manifest(self) -> AdapterManifest:
        return AdapterManifest(
            adapter_id="audio_rhythm.pdoom",
            name="音乐智能卡点适配器",
            category="audio_rhythm",
            source_project="pdoom-video",
            version="1.0.0",
            requires_network=False,
            requires_node=False,
            timeout_sec=12.0,
            supported_presets=list(BEAT_PRESETS.keys()),
        )

    def health_check(self) -> tuple[bool, str]:
        ff = get_ffmpeg_executable()
        return (bool(ff), "FFmpeg + NumPy 节奏引擎就绪" if ff else "未检测到 FFmpeg")

    def execute(self, req: AdapterInput) -> AdapterOutput:
        timeline = req.context_10d.get("03_timeline_structure", {}).get("main_video_track", [])
        total_dur = float(req.context_10d.get("03_timeline_structure", {}).get("total_duration_sec", 0.0))
        assets_map = {a["asset_id"]: a for a in req.context_10d.get("01_assets_library", [])}

        if not timeline:
            return AdapterOutput(
                ok=False,
                adapter_id=self.manifest().adapter_id,
                summary="当前时间线为空，请先排片后再执行音乐卡点。",
                warnings=["时间线为空"],
            )

        bgm_path = str(req.params.get("bgm_path") or "").strip()
        preset_key = str(req.params.get("preset") or "vlog_upbeat")
        preset_cfg = BEAT_PRESETS.get(preset_key, BEAT_PRESETS["vlog_upbeat"])
        sensitivity = float(req.params.get("sensitivity", 0.6))
        snap_tol = float(req.params.get("snap_tolerance_sec", 0.45))

        beats: list[float] = []
        bpm = float(preset_cfg["bpm"])
        source_mode = "virtual_bpm_grid"
        fallback_used = False

        # 1. 优先从用户上传的真实 BGM 提取鼓点
        if bgm_path and Path(bgm_path).exists():
            beats, detected_bpm = detect_audio_beats(bgm_path, sensitivity=sensitivity)
            if len(beats) >= 3:
                bpm = detected_bpm
                source_mode = "bgm_beats"

        # 2. 若无 BGM 或 BGM 过于平缓，优雅降级为虚拟 BPM 黄金节奏网格
        if len(beats) < 3:
            beats = generate_virtual_beat_grid(total_dur, bpm=bpm)
            source_mode = "virtual_bpm_grid"
            fallback_used = True

        # 3. 计算主轨每个镜头的最佳鼓点吸附裁剪指令（绝不破坏锁定镜头和源素材长度边界）
        actions: list[dict[str, Any]] = [
            EditAction.create(
                "update_project_settings",
                f"写入 {len(beats)} 个节拍锚点（{bpm} BPM）",
                {"beat_times_sec": beats[:120]},
            ).__dict__
        ]

        acc = 0.0
        snapped_count = 0
        for c in timeline:
            cid = c["clip_id"]
            dur = float(c["duration_sec"])
            in_s, out_s = float(c["source_in_out"][0]), float(c["source_in_out"][1])
            raw_span = max(0.2, out_s - in_s)
            speed = round(raw_span / max(0.2, dur), 3)
            max_asset_dur = float(assets_map.get(c["asset_id"], {}).get("duration_sec", out_s))

            if c.get("locked"):
                acc += dur
                continue

            target_end = acc + dur
            # 找到离当前切点最近的鼓点
            nearest = min(beats, key=lambda b: abs(b - target_end))
            delta = nearest - target_end
            if 0.06 <= abs(delta) <= snap_tol:
                new_dur = max(0.8, dur + delta)
                new_out = round(min(max_asset_dur, in_s + new_dur * speed), 2)
                if new_out > in_s + 0.5 and abs(new_out - out_s) >= 0.05:
                    actions.append(
                        EditAction.create(
                            "trim_clip",
                            f"将 {cid} 切点吸附至 {nearest:.2f}s 鼓点（调整出点为 {new_out}s）",
                            {
                                "clip_id": cid,
                                "in_sec": in_s,
                                "out_sec": new_out,
                                "beat_aligned": True,
                            },
                        ).__dict__
                    )
                    snapped_count += 1
                    acc += (new_out - in_s) / max(0.5, speed)
                    continue
            acc += dur

        mode_label = (
            f"已从自定义 BGM 识别到 {len(beats)} 个鼓点（约 {bpm} BPM）"
            if source_mode == "bgm_beats"
            else f"当前未上传自定义 BGM，已优雅降级按「{preset_cfg['label']}」生成 {len(beats)} 个节拍锚点"
        )
        return AdapterOutput(
            ok=True,
            adapter_id=self.manifest().adapter_id,
            summary=f"{mode_label}，规划了 {snapped_count} 处主轨切点卡点吸附。",
            proposed_actions=actions,
            diagnostics={
                "source_mode": source_mode,
                "bpm": bpm,
                "beat_count": len(beats),
                "beat_times_sec": beats[:40],
                "snapped_clips": snapped_count,
                "available_presets": BEAT_PRESETS,
            },
            fallback_used=fallback_used,
        )
