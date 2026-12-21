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


def _make_clip(path: Path, color: str, dur: float = 4.0) -> None:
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


def run_multitrack_pip_test() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="jianyi_multipip_"))
    try:
        v1 = tmp / "main.mp4"
        v2 = tmp / "pip_a.mp4"
        v3 = tmp / "pip_b.mp4"
        _make_clip(v1, "steelblue", 4.0)
        _make_clip(v2, "crimson", 3.0)
        _make_clip(v3, "gold", 3.0)

        proj = EDLProject(
            project_id="proj_multipip_test",
            title="同屏多画中画测试",
            aspect_ratio="9:16",
            assets=[
                MediaAsset("asset_01", str(v1), "main.mp4", 4.0, 640, 360, 30.0, v1.stat().st_size, has_audio=True),
                MediaAsset("asset_02", str(v2), "pip_a.mp4", 3.0, 640, 360, 30.0, v2.stat().st_size, has_audio=True),
                MediaAsset("asset_03", str(v3), "pip_b.mp4", 3.0, 640, 360, 30.0, v3.stat().st_size, has_audio=True),
            ],
            timeline=[TimelineClip("clip_01", "asset_01", 0.0, 3.6)],
        )
        mgr = EDLVersionManager(proj)

        # 在同一时刻 0.4s 连续添加 2 个画中画：验证自动分轨（track 0 & track 1）且自动避让不同角落
        p2, applied, _ = mgr.apply_actions(
            [
                EditAction.create("add_pip", "加画中画1", {"asset_id": "asset_02", "timeline_start_sec": 0.4, "duration_sec": 2.2}),
                EditAction.create("add_pip", "加画中画2", {"asset_id": "asset_03", "timeline_start_sec": 0.4, "duration_sec": 2.2}),
            ],
            "添加同屏双画中画",
        )
        assert len(applied) == 2
        assert len(p2.pip_clips) == 2
        assert p2.pip_clips[0].track_index == 0
        assert p2.pip_clips[1].track_index == 1
        assert p2.pip_clips[0].position != p2.pip_clips[1].position

        # 拖动第一个画中画到自由坐标 (0.12, 0.25) 并缩放为 0.40
        pid1 = p2.pip_clips[0].pip_id
        p3, applied3, _ = mgr.apply_actions(
            [
                EditAction.create(
                    "update_pip",
                    "自由拖动位置与缩放",
                    {"pip_id": pid1, "x": 0.12, "y": 0.25, "scale": 0.40, "z_index": 3},
                )
            ],
            "自由调整画中画",
        )
        assert applied3
        assert p3.pip_clips[0].position == "custom"
        assert p3.pip_clips[0].x == 0.12 and p3.pip_clips[0].y == 0.25
        assert p3.pip_clips[0].z_index == 3

        # 真实 FFmpeg 导出，验证同屏 2 个画中画按自由坐标与层级正确合成
        out_mp4 = tmp / "multipip_out.mp4"
        res = render_edl_to_mp4(p3, out_mp4, resolution="720p", keep_audio=True)
        assert out_mp4.exists() and res["pip_count_applied"] == 2
        assert res["qa_report"]["passed"] is True

        print("MULTITRACK_PIP_FREE_DRAG_AND_RENDER_OK!")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    run_multitrack_pip_test()
