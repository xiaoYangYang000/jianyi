from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from core.models import KeyframeInfo, MediaAsset, SubShot
from core.renderer import has_audio_stream


def extract_basic_metadata(
    video_path: str | Path,
    asset_id: str,
    keyframe_dir: str | Path,
    capture_order: int = 0,
) -> MediaAsset:
    """[B03] 快速提取导入视频的基础元数据与首帧缩略图（不阻塞上传响应）。"""
    vpath = Path(video_path).resolve()
    kf_dir = Path(keyframe_dir)
    kf_dir.mkdir(parents=True, exist_ok=True)

    cap = cv2.VideoCapture(str(vpath))
    if not cap.isOpened():
        raise RuntimeError(f"无法打开视频文件：{vpath}")

    fps = float(cap.get(cv2.CAP_PROP_FPS) or 25.0)
    frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    duration_sec = round(frame_count / fps, 2) if frame_count > 0 and fps > 0 else 0.0
    file_size_bytes = os.path.getsize(vpath)

    keyframes: list[KeyframeInfo] = []
    ret, frame = cap.read()
    if ret:
        h, w = frame.shape[:2]
        small = cv2.resize(frame, (480, max(1, int(h * 480 / float(w))))) if w > 480 else frame
        thumb_path = kf_dir / f"{asset_id}_thumb.jpg"
        cv2.imwrite(str(thumb_path), small, [int(cv2.IMWRITE_JPEG_QUALITY), 75])
        keyframes.append(
            KeyframeInfo(
                timestamp_sec=0.0,
                image_path=str(thumb_path),
                size_bytes=os.path.getsize(thumb_path),
            )
        )
    cap.release()

    return MediaAsset(
        asset_id=asset_id,
        file_path=str(vpath),
        filename=vpath.name,
        duration_sec=duration_sec,
        width=width,
        height=height,
        fps=round(fps, 2),
        file_size_bytes=file_size_bytes,
        has_audio=has_audio_stream(vpath),
        analyzed=False,
        capture_order=capture_order,
        keyframes=keyframes,
    )


def _sharpness_and_exposure(gray: np.ndarray) -> tuple[float, float, float]:
    lap_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    sharp_score = round(min(100.0, (lap_var / 220.0) * 100.0), 1)
    bright = float(np.mean(gray))
    dark_ratio = float(np.mean(gray < 25))
    over_ratio = float(np.mean(gray > 235))

    if 55.0 <= bright <= 200.0:
        b_sc = 100.0
    elif bright < 55.0:
        b_sc = max(0.0, (bright / 55.0) * 100.0)
    else:
        b_sc = max(0.0, ((255.0 - bright) / 55.0) * 100.0)

    exp_score = round(max(0.0, min(100.0, b_sc - max(0.0, (dark_ratio + over_ratio - 0.15) * 150.0))), 1)
    return sharp_score, round(bright, 1), exp_score


def _hsv_hist(frame_bgr: np.ndarray) -> np.ndarray:
    hsv = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1], None, [16, 8], [0, 180, 0, 256])
    cv2.normalize(hist, hist)
    return hist.flatten()


def _motion_vector(prev_gray: np.ndarray, curr_gray: np.ndarray) -> tuple[float, float]:
    pts = cv2.goodFeaturesToTrack(prev_gray, maxCorners=60, qualityLevel=0.05, minDistance=12)
    if pts is None or len(pts) < 4:
        return 0.0, 0.0
    nxt, st, _ = cv2.calcOpticalFlowPyrLK(prev_gray, curr_gray, pts, None)
    if nxt is None or st is None:
        return 0.0, 0.0
    g_old = pts[st.ravel() == 1]
    g_new = nxt[st.ravel() == 1]
    if len(g_old) < 3:
        return 0.0, 0.0
    diff = g_new - g_old
    return float(np.median(diff[:, 0, 0])), float(np.median(diff[:, 0, 1]))


def _stability_score(motions: list[tuple[float, float]]) -> float:
    if len(motions) < 2:
        return 100.0
    accel = np.diff(np.array(motions, dtype=np.float32), axis=0)
    jitter = float(np.mean(np.linalg.norm(accel, axis=1)))
    return round(max(0.0, min(100.0, 100.0 - max(0.0, jitter - 2.0) * 4.2)), 1)


def _explain_low_quality(sharp: float, stab: float, exp: float) -> str:
    reasons: list[str] = []
    if sharp < 22.0:
        reasons.append("画面模糊/失焦")
    if stab < 38.0:
        reasons.append("镜头明显抖动")
    if exp < 40.0:
        reasons.append("曝光异常（过暗或过曝）")
    return "、".join(reasons)


def probe_video_asset(
    video_path: str | Path,
    asset_id: str,
    keyframe_dir: str | Path,
    capture_order: int = 0,
    sample_interval_sec: float = 0.5,
    max_keyframe_width: int = 480,
    min_subshot_sec: float = 1.5,
    location_hint: str = "",
) -> MediaAsset:
    """
    [B03 / B04 / B05] 端侧完整媒体分析：
    1. HSV 直方图巴氏距离自适应镜头切分（生成 SubShot）；
    2. 三维画质体检（拉普拉斯清晰度 + 稀疏光流加速度防抖 + 曝光度）及低质原因解释；
    3. 每个子镜头优选最清晰代表帧压缩保存，最大化端云省流量。
    """
    vpath = Path(video_path).resolve()
    kf_dir = Path(keyframe_dir)
    kf_dir.mkdir(parents=True, exist_ok=True)

    cap = cv2.VideoCapture(str(vpath))
    if not cap.isOpened():
        raise RuntimeError(f"无法打开视频文件：{vpath}")

    fps = float(cap.get(cv2.CAP_PROP_FPS) or 25.0)
    frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    duration_sec = round(frame_count / fps, 2) if frame_count > 0 and fps > 0 else 0.0
    file_size_bytes = os.path.getsize(vpath)

    step = max(1, int(round(fps * max(0.25, sample_interval_sec))))
    samples: list[dict[str, Any]] = []
    hist_diffs: list[float] = []
    prev_h: np.ndarray | None = None
    prev_g: np.ndarray | None = None

    idx = 0
    while True:
        ret, frame = cap.read()
        if not ret:
            break
        if idx % step == 0:
            ts = round(idx / fps, 2)
            h, w = frame.shape[:2]
            small = cv2.resize(frame, (max_keyframe_width, max(1, int(h * max_keyframe_width / float(w))))) if w > max_keyframe_width else frame.copy()
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            sharp, bright, exp = _sharpness_and_exposure(gray)
            hist = _hsv_hist(small)
            h_diff = float(cv2.compareHist(prev_h, hist, cv2.HISTCMP_BHATTACHARYYA)) if prev_h is not None else 0.0
            mv = _motion_vector(prev_g, gray) if prev_g is not None else (0.0, 0.0)
            hist_diffs.append(h_diff)
            samples.append(
                {
                    "ts": ts,
                    "frame": small,
                    "sharp": sharp,
                    "bright": bright,
                    "exp": exp,
                    "h_diff": h_diff,
                    "mv": mv,
                }
            )
            prev_h, prev_g = hist, gray
        idx += 1
    cap.release()

    if not samples:
        return extract_basic_metadata(vpath, asset_id, kf_dir, capture_order)

    # 1. 自适应镜头边界切分 + 长镜头自动二次拆分（保证长视频能产出多段可穿插子镜头）
    diffs_arr = np.array(hist_diffs[1:], dtype=np.float32) if len(hist_diffs) > 1 else np.array([0.0])
    cut_th = max(0.36, float(np.mean(diffs_arr) + 1.8 * np.std(diffs_arr)))
    raw_bounds = [0]
    for i in range(1, len(samples)):
        if samples[i]["h_diff"] > cut_th and (samples[i]["ts"] - samples[raw_bounds[-1]]["ts"]) >= min_subshot_sec:
            raw_bounds.append(i)
    raw_bounds.append(len(samples))

    # 对超过 4.5 秒的连续长镜头按 ~3.2 秒均匀细分，最多拆出 6 段供后续交叉剪辑
    bounds = [raw_bounds[0]]
    for b_idx in range(len(raw_bounds) - 1):
        s_i, e_i = raw_bounds[b_idx], raw_bounds[b_idx + 1]
        seg_start_ts = samples[s_i]["ts"]
        seg_end_ts = samples[e_i]["ts"] if e_i < len(samples) else duration_sec
        seg_dur = seg_end_ts - seg_start_ts
        if seg_dur > 4.5 and (e_i - s_i) >= 4:
            n_parts = min(5, max(2, int(round(seg_dur / 3.2))))
            step_i = max(2, (e_i - s_i) // n_parts)
            cur = s_i + step_i
            while cur < e_i - 1 and len(bounds) < 6:
                bounds.append(cur)
                cur += step_i
        bounds.append(e_i)
    bounds = sorted(set(bounds))

    subshots: list[SubShot] = []
    keyframes: list[KeyframeInfo] = []

    for s_idx in range(len(bounds) - 1):
        seg = samples[bounds[s_idx] : bounds[s_idx + 1]]
        if not seg:
            continue
        st_sec = seg[0]["ts"]
        ed_sec = samples[bounds[s_idx + 1]]["ts"] if bounds[s_idx + 1] < len(samples) else duration_sec
        ed_sec = max(st_sec + 0.4, round(ed_sec, 2))

        a_sharp = round(float(np.mean([x["sharp"] for x in seg])), 1)
        a_exp = round(float(np.mean([x["exp"] for x in seg])), 1)
        motions = [x["mv"] for x in seg]
        stab = _stability_score(motions)
        motion_energy = round(float(np.mean([float(np.hypot(m[0], m[1])) for m in motions])), 2) if motions else 0.0
        q = round(0.45 * a_sharp + 0.35 * stab + 0.20 * a_exp, 1)
        bad = q < 42.0 or a_sharp < 20.0 or stab < 35.0

        best = max(seg, key=lambda x: x["sharp"] * 0.7 + x["exp"] * 0.3)
        kf_path = kf_dir / f"{asset_id}_sub_{s_idx:02d}.jpg"
        cv2.imwrite(str(kf_path), best["frame"], [int(cv2.IMWRITE_JPEG_QUALITY), 75])
        keyframes.append(
            KeyframeInfo(
                timestamp_sec=best["ts"],
                image_path=str(kf_path),
                sharpness_score=best["sharp"],
                brightness_score=best["bright"],
                stability_score=stab,
                exposure_score=best["exp"],
                size_bytes=os.path.getsize(kf_path),
            )
        )
        subshots.append(
            SubShot(
                subshot_id=f"{asset_id}_s{s_idx + 1:02d}",
                asset_id=asset_id,
                start_sec=round(st_sec, 2),
                end_sec=min(duration_sec, ed_sec),
                quality_score=q,
                sharpness_score=a_sharp,
                stability_score=stab,
                exposure_score=a_exp,
                motion_energy=motion_energy,
                is_shaky_or_blurry=bad,
                best_timestamp_sec=best["ts"],
                keyframe_path=str(kf_path),
            )
        )

    o_sharp = round(float(np.mean([s.sharpness_score for s in subshots])), 1)
    o_stab = round(float(np.mean([s.stability_score for s in subshots])), 1)
    o_exp = round(float(np.mean([s.exposure_score for s in subshots])), 1)
    o_q = round(0.45 * o_sharp + 0.35 * o_stab + 0.20 * o_exp, 1)
    o_bad = o_q < 42.0 or o_sharp < 20.0 or o_stab < 35.0
    reason = _explain_low_quality(o_sharp, o_stab, o_exp) if o_bad else ""

    return MediaAsset(
        asset_id=asset_id,
        file_path=str(vpath),
        filename=vpath.name,
        duration_sec=duration_sec,
        width=width,
        height=height,
        fps=round(fps, 2),
        file_size_bytes=file_size_bytes,
        has_audio=has_audio_stream(vpath),
        analyzed=True,
        quality_score=o_q,
        sharpness_score=o_sharp,
        stability_score=o_stab,
        exposure_score=o_exp,
        is_shaky_or_blurry=o_bad,
        low_quality_reason=reason,
        location_hint=location_hint,
        capture_order=capture_order,
        keyframes=keyframes,
        subshots=subshots,
    )


def compute_bandwidth_stats(assets: list[MediaAsset]) -> dict[str, Any]:
    raw_b = sum(a.file_size_bytes for a in assets)
    kf_b = sum(k.size_bytes for a in assets for k in a.keyframes)
    saved = round((1.0 - kf_b / raw_b) * 100.0, 2) if raw_b > 0 else 0.0
    return {
        "raw_video_total_kb": round(raw_b / 1024.0, 1),
        "uploaded_keyframes_total_kb": round(kf_b / 1024.0, 1),
        "bandwidth_saved_percent": saved,
        "keyframe_count": sum(len(a.keyframes) for a in assets),
        "subshot_count": sum(len(a.subshots) for a in assets),
    }
