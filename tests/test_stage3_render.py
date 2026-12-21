from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.models import EDLProject, MediaAsset, PipClip, TimelineClip
from core.renderer import get_ffmpeg_executable, render_edl_to_mp4


def _make_color_clip(path: Path, color: str, freq: int, dur: float = 3.5) -> None:
    ff = get_ffmpeg_executable()
    subprocess.run(
        [
            ff, "-y",
            "-f", "lavfi", "-i", f"color=c={color}:s=640x360:d={dur}:r=25",
            "-f", "lavfi", "-i", f"sine=frequency={freq}:duration={dur}",
            "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest", str(path),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )


def run_stage3_render_test() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="jianyi_stage3_render_"))
    try:
        v1 = tmp / "wide.mp4"
        v2 = tmp / "mid.mp4"
        v3 = tmp / "close.mp4"
        _make_color_clip(v1, "steelblue", 440, 3.5)
        _make_color_clip(v2, "seagreen", 520, 3.5)
        _make_color_clip(v3, "darkorange", 600, 3.5)

        proj = EDLProject(
            project_id="proj_stage3_test",
            title="阶段三多轨渲染测试",
            aspect_ratio="9:16",
            color_preset="cinematic_teal",
            j_cut_sec=0.35,
            assets=[
                MediaAsset("asset_01", str(v1), "wide.mp4", 3.5, 640, 360, 25.0, v1.stat().st_size, has_audio=True),
                MediaAsset("asset_02", str(v2), "mid.mp4", 3.5, 640, 360, 25.0, v2.stat().st_size, has_audio=True),
                MediaAsset("asset_03", str(v3), "close.mp4", 3.5, 640, 360, 25.0, v3.stat().st_size, has_audio=True),
            ],
            timeline=[
                TimelineClip(
                    "clip_01", "asset_01", 0.0, 2.6, speed=1.0,
                    transition="fade", transition_duration=0.4,
                    camera_motion="zoom_in_slow", title_overlay="雪山行记",
                    subtitle_text="清晨出发向雪山前行",
                ),
                TimelineClip(
                    "clip_02", "asset_02", 0.0, 2.6, speed=1.1,
                    transition="slide", transition_duration=0.4,
                    camera_motion="pan_right",
                    subtitle_text="沿途风景一览无余",
                ),
                TimelineClip(
                    "clip_03", "asset_03", 0.0, 2.4, speed=1.0,
                    transition="cut",
                    camera_motion="zoom_out_slow",
                    subtitle_text="日照金山收尾",
                ),
            ],
            pip_clips=[
                PipClip("pip_01", "asset_03", timeline_start_sec=0.6, in_sec=0.0, out_sec=1.8, position="top-right", scale=0.34),
                PipClip("pip_02", "asset_01", timeline_start_sec=3.0, in_sec=0.0, out_sec=1.8, position="bottom-left", scale=0.30),
            ],
        )

        cache_dir = tmp / "clip_cache"
        out1 = tmp / "out_v1.mp4"
        res1 = render_edl_to_mp4(proj, out1, resolution="720p", keep_audio=True, cache_dir=cache_dir)

        assert out1.exists() and out1.stat().st_size > 15000
        assert res1["transitions_applied"] == 2
        assert res1["pip_count_applied"] == 2
        assert res1["color_preset"] == "cinematic_teal"
        assert res1["cache_hits"] == 0
        qa = res1["qa_report"]
        assert qa["passed"] is True, f"QA 未通过: {qa}"
        assert qa["video_stream_ok"] is True
        assert qa["audio_stream_ok"] is True
        assert qa["resolution_matched"] is True
        assert qa["actual_resolution"] == "720x1280"
        assert qa["black_frame_warnings"] == []

        # 二次渲染仅修改第 2 段字幕与画中画位置，验证 clip_01 和 clip_03 命中增量缓存（cache_hits == 2）
        proj.version = 2
        proj.timeline[1].subtitle_text = "微调后的新字幕"
        proj.pip_clips[0].position = "bottom-right"
        out2 = tmp / "out_v2.mp4"
        res2 = render_edl_to_mp4(proj, out2, resolution="720p", keep_audio=True, cache_dir=cache_dir)
        assert out2.exists() and res2["cache_hits"] == 2
        assert res2["rendered_clips"] == 1
        assert res2["qa_report"]["passed"] is True

        print("STAGE3_MULTITRACK_RENDER_AND_QA_ALL_OK!")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    run_stage3_render_test()
