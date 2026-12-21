from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.edl_manager import EDLVersionManager
from core.models import EDLProject, EditAction, MediaAsset, TimelineClip
from core.renderer import get_ffmpeg_executable, render_edl_to_mp4


def _make_clip(path: Path, color: str, dur: float = 3.0) -> None:
    ff = get_ffmpeg_executable()
    subprocess.run(
        [
            ff, "-y",
            "-f", "lavfi", "-i", f"color=c={color}:s=640x360:d={dur}:r=30",
            "-f", "lavfi", "-i", f"sine=frequency=440:duration={dur}",
            "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest", str(path),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )


def run_multitrack_subtitles_test() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="jianyi_multisub_"))
    try:
        v1 = tmp / "c1.mp4"
        v2 = tmp / "c2.mp4"
        _make_clip(v1, "steelblue", 2.5)
        _make_clip(v2, "seagreen", 2.5)

        proj = EDLProject(
            project_id="proj_multisub_test",
            title="跨镜多字幕轨测试",
            aspect_ratio="9:16",
            assets=[
                MediaAsset("asset_01", str(v1), "c1.mp4", 2.5, 640, 360, 30.0, v1.stat().st_size, has_audio=True),
                MediaAsset("asset_02", str(v2), "c2.mp4", 2.5, 640, 360, 30.0, v2.stat().st_size, has_audio=True),
            ],
            timeline=[
                TimelineClip("clip_01", "asset_01", 0.0, 2.2),
                TimelineClip("clip_02", "asset_02", 0.0, 2.2),
            ],
        )
        mgr = EDLVersionManager(proj)

        # 添加两条时间重叠且跨越 clip_01 与 clip_02 的独立字幕（底部 + 顶部）
        p2, applied, _ = mgr.apply_actions(
            [
                EditAction.create("add_subtitle_item", "加底部跨镜字幕", {"text": "跨越两个镜头的底部口述", "start_sec": 0.4, "end_sec": 3.8, "position": "bottom"}),
                EditAction.create("add_subtitle_item", "加顶部地点标签", {"text": "Day 1 · 珠峰大本营", "start_sec": 0.2, "end_sec": 4.0, "position": "top"}),
            ],
            "添加双层跨镜字幕",
        )
        assert len(applied) == 2
        assert len(p2.subtitles) == 2
        assert p2.subtitles[0].track_index == 0
        assert p2.subtitles[1].track_index == 1

        # 自由拖动第二条字幕到自定义坐标 (0.35, 0.28)
        sid2 = p2.subtitles[1].sub_id
        p3, applied3, _ = mgr.apply_actions(
            [EditAction.create("update_subtitle_item", "拖动顶部标签", {"sub_id": sid2, "x": 0.35, "y": 0.28})],
            "自由拖动字幕",
        )
        assert applied3 and p3.subtitles[1].position == "custom"

        # 真实 FFmpeg 导出，验证 2 条独立多字幕轨全部正确烧录
        out_mp4 = tmp / "multisub_out.mp4"
        res = render_edl_to_mp4(p3, out_mp4, resolution="720p", keep_audio=True)
        assert out_mp4.exists() and res["subtitle_tracks_applied"] == 2
        assert res["qa_report"]["passed"] is True

        print("MULTITRACK_SUBTITLES_CROSS_CLIP_AND_RENDER_OK!")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    run_multitrack_subtitles_test()
