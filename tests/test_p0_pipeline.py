from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.cross_modal_matcher import compute_cross_modal_matrix
from core.edl_manager import EDLVersionManager, parse_nl_edit_actions, validate_edl
from core.media_probe import probe_video_asset
from core.models import EditAction
from core.narration_parser import parse_narration_structure
from core.renderer import get_ffmpeg_executable, has_audio_stream, render_edl_to_mp4
from core.sequence_optimizer import build_optimized_edl


def _make_av_clip(path: Path, freq: int, src_filter: str = "testsrc", blur: bool = False) -> Path:
    ff = get_ffmpeg_executable()
    path.parent.mkdir(parents=True, exist_ok=True)
    vf = "gblur=sigma=18" if blur else "null"
    subprocess.run(
        [
            ff, "-y",
            "-f", "lavfi", "-i", f"{src_filter}=duration=3.5:size=640x360:rate=25",
            "-f", "lavfi", "-i", f"sine=frequency={freq}:duration=3.5",
            "-vf", vf,
            "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", "-shortest", str(path),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    return path


def test_p0_full_pipeline() -> None:
    work = ROOT / "test_workspace"
    raw_dir, kf_dir, out_dir = work / "raw", work / "kf", work / "out"

    # 1. 准备 3 段真实带音轨视频（2 清晰 + 1 模糊废片）
    v1 = _make_av_clip(raw_dir / "01_cafe_exterior.mp4", 440, "testsrc", blur=False)
    v2 = _make_av_clip(raw_dir / "02_iced_americano.mp4", 520, "testsrc2", blur=False)
    v3 = _make_av_clip(raw_dir / "03_blurry_walk.mp4", 330, "testsrc", blur=True)

    a1 = probe_video_asset(v1, "asset_01", kf_dir, capture_order=1, location_hint="老街手冲咖啡门头")
    a2 = probe_video_asset(v2, "asset_02", kf_dir, capture_order=2, location_hint="冰美式特写吧台")
    a3 = probe_video_asset(v3, "asset_03", kf_dir, capture_order=3, location_hint="走路随手拍")
    a1.shot_scale, a2.shot_scale, a3.shot_scale = "远景", "特写", "中景"
    assert a1.has_audio and a2.has_audio
    assert a3.is_shaky_or_blurry is True

    # 2. [P0-1] 口述语义解析与叙事结构提取
    raw_narration = [
        {"text": "嗯，周末来到老街手冲咖啡，门头很有复古感。", "source_asset_id": "asset_01"},
        {"text": "就是说点了一杯冰美式22块，口感清爽适合自习。", "source_asset_id": "asset_02"},
        {"text": "总体来说性价比很高，下次还来。", "source_asset_id": "asset_03"},
    ]
    segs, facts = parse_narration_structure(raw_narration, theme="探店")
    assert len(segs) == 3
    assert segs[0].role == "intro" and segs[2].role == "outro"
    assert "嗯" not in segs[0].clean_text and "就是说" not in segs[1].clean_text
    assert any(f.category == "price" and f.extracted_value == "22元" for f in facts)
    assert any(f.category == "place" and "老街手冲咖啡" in f.extracted_value for f in facts)

    # 3. [P0-2 & P0-3] 跨模态匹配矩阵 + Beam Search 全局序列优化
    matrix = compute_cross_modal_matrix(segs, [a1, a2, a3])
    assert matrix[("seg_01", "asset_01")].total_score > matrix[("seg_01", "asset_03")].total_score

    edl_v1 = build_optimized_edl("老街咖啡探店", "探店", [a1, a2, a3], segs, facts, target_duration_sec=8.0, aspect_ratio="9:16")
    assert validate_edl(edl_v1) == []
    assert edl_v1.timeline[0].asset_id == "asset_01"
    assert edl_v1.timeline[1].asset_id == "asset_02"

    # 4. [P0-4] EDL 校验、锁定保护、自然语言微调与无损回滚
    mgr = EDLVersionManager(edl_v1)
    # 锁定第 1 段，验证删除第 1 段会被安全拦截
    mgr.apply_actions([EditAction.create("toggle_lock", "锁定 clip_01", {"clip_id": "clip_01", "locked": True})], "lock")
    _, applied_del, warns_del = mgr.apply_actions([EditAction.create("remove_clip", "删 clip_01", {"clip_id": "clip_01"})], "try_del_locked")
    assert not applied_del and any("已锁定" in w for w in warns_del)
    # 解锁后执行复合微调指令
    mgr.apply_actions([EditAction.create("toggle_lock", "解锁 clip_01", {"clip_id": "clip_01", "locked": False})], "unlock")
    acts = parse_nl_edit_actions(mgr.current, "删掉太晃的镜头，开头节奏加快到1.25倍速，价格其实是25元")
    edl_v_refined, applied, _ = mgr.apply_actions(acts, "复合微调")
    assert len(applied) == 3
    assert edl_v_refined.timeline[0].speed == 1.25
    assert any("25元" in c.subtitle_text for c in edl_v_refined.timeline)
    assert all(c.asset_id != "asset_03" for c in edl_v_refined.timeline)

    # 5. [P0-5] 真实带音轨视频端到端渲染
    r_v1 = render_edl_to_mp4(mgr.get_version(1), out_dir / "p0_v1.mp4", keep_audio=True)
    r_v2 = render_edl_to_mp4(edl_v_refined, out_dir / "p0_v2.mp4", keep_audio=True)
    assert has_audio_stream(r_v1["output_path"]) and has_audio_stream(r_v2["output_path"])
    assert r_v2["clip_count"] == 2

    # 验证无损回滚到 v1
    rolled = mgr.rollback(1)
    assert rolled.version == 1 and len(rolled.timeline) == 3

    print("ALL_P0_TESTS_PASSED:", {"v1": r_v1, "v2": r_v2, "versions": mgr.versions})


if __name__ == "__main__":
    test_p0_full_pipeline()
