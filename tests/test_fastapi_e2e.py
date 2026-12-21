from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from backend.main import app
from core.renderer import get_ffmpeg_executable


def _make_sample_mp4(path: Path, freq: int, blur: bool = False) -> Path:
    ff = get_ffmpeg_executable()
    vf = "gblur=sigma=18" if blur else "null"
    subprocess.run(
        [
            ff, "-y",
            "-f", "lavfi", "-i", "testsrc=duration=3.2:size=640x360:rate=25",
            "-f", "lavfi", "-i", f"sine=frequency={freq}:duration=3.2",
            "-vf", vf,
            "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", "-shortest", str(path),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    return path


def test_fastapi_full_lifecycle() -> None:
    client = TestClient(app)
    assert client.get("/health").json()["status"] == "ok"

    # 1. 创建项目
    r_create = client.post(
        "/api/v1/projects",
        json={"title": "老街咖啡探店实测", "theme": "美食探店", "aspect_ratio": "9:16", "target_duration_sec": 8.0},
    )
    assert r_create.status_code == 200
    proj = r_create.json()["data"]
    pid = proj["project_id"]
    assert len(proj["shot_plan"]) >= 4

    with tempfile.TemporaryDirectory() as tmp:
        tdir = Path(tmp)
        v1 = _make_sample_mp4(tdir / "cafe_door.mp4", 440, blur=False)
        v2 = _make_sample_mp4(tdir / "americano.mp4", 520, blur=False)
        v3 = _make_sample_mp4(tdir / "blurry.mp4", 330, blur=True)

        # 2. 批量上传视频
        with v1.open("rb") as f1, v2.open("rb") as f2, v3.open("rb") as f3:
            r_up = client.post(
                f"/api/v1/projects/{pid}/assets/upload",
                data={"kind": "video"},
                files=[
                    ("files", ("cafe_door.mp4", f1, "video/mp4")),
                    ("files", ("americano.mp4", f2, "video/mp4")),
                    ("files", ("blurry.mp4", f3, "video/mp4")),
                ],
            )
        assert r_up.status_code == 200
        assert len(r_up.json()["data"]["uploaded"]) == 3

    # 3. 端侧三维质检与镜头切分 + 缺口检测
    r_an = client.post(f"/api/v1/projects/{pid}/assets/analyze", json={"enable_vlm": False, "sample_interval_sec": 0.5})
    assert r_an.status_code == 200
    an_data = r_an.json()["data"]
    assert an_data["assets"][2]["is_shaky_or_blurry"] is True
    assert an_data["bandwidth_stats"]["bandwidth_saved_percent"] > 50.0

    # 修改素材标签与景别
    client.patch(f"/api/v1/projects/{pid}/assets/asset_01", json={"shot_scale": "远景", "location_hint": "老街手冲咖啡门头"})
    client.patch(f"/api/v1/projects/{pid}/assets/asset_02", json={"shot_scale": "特写", "location_hint": "冰美式特写"})
    r_gaps = client.get(f"/api/v1/projects/{pid}/shot-gaps")
    assert r_gaps.status_code == 200

    # 4. 口述语义结构化
    r_nar = client.post(
        f"/api/v1/projects/{pid}/narration/parse",
        json={
            "inputs": [
                {"text": "嗯，今天去了这家老街手冲咖啡，门头环境很舒服。", "source_asset_id": "asset_01"},
                {"text": "点了一杯冰美式22块，口感清爽。", "source_asset_id": "asset_02"},
                {"text": "刚才走路拍了一段。", "source_asset_id": "asset_03"},
            ]
        },
    )
    assert r_nar.status_code == 200
    nar_data = r_nar.json()["data"]
    assert len(nar_data["segments"]) == 3
    assert len(nar_data["fact_checks"]) >= 2

    # 5. 生成粗剪 EDL
    r_edl = client.post(f"/api/v1/projects/{pid}/edl/generate", json={"mode": "multi", "cut_mode": "narration_1v1"})
    assert r_edl.status_code == 200
    edl_v1 = r_edl.json()["data"]["edl"]
    assert len(edl_v1["timeline"]) == 3

    # 6. 渲染初版 v1
    r_ren1 = client.post(f"/api/v1/projects/{pid}/render", json={"resolution": "720p", "keep_audio": True})
    assert r_ren1.status_code == 200
    assert r_ren1.json()["data"]["cache_hits"] == 0

    # 7. 自然语言微调预览 → 确认执行 → 增量缓存渲染 v2
    r_parse_act = client.post(
        f"/api/v1/projects/{pid}/edl/actions/parse",
        json={"instruction": "删掉太晃的镜头，价格其实是25元"},
    )
    proposed = r_parse_act.json()["data"]["proposed_actions"]
    assert len(proposed) == 2

    r_apply = client.post(
        f"/api/v1/projects/{pid}/edl/actions/apply",
        json={"actions": proposed, "instruction": "删废片+改价格"},
    )
    assert r_apply.status_code == 200
    assert r_apply.json()["data"]["edl"]["version"] == 2

    r_ren2 = client.post(f"/api/v1/projects/{pid}/render", json={"resolution": "720p", "keep_audio": True})
    assert r_ren2.status_code == 200
    assert r_ren2.json()["data"]["cache_hits"] == 1  # 第 1 段未改，直接命中缓存！

    # 8. 版本回滚与性能指标查询
    r_rb = client.post(f"/api/v1/projects/{pid}/edl/rollback", json={"target_version": 1})
    assert r_rb.status_code == 200
    assert r_rb.json()["data"]["edl"]["version"] == 1

    r_met = client.get(f"/api/v1/projects/{pid}/metrics")
    assert r_met.status_code == 200
    assert r_met.json()["data"]["render_runs"] == 2

    # 9. 清理测试项目
    r_del = client.delete(f"/api/v1/projects/{pid}")
    assert r_del.status_code == 200
    print("FASTAPI_E2E_ALL_21_FLOWS_OK!")


if __name__ == "__main__":
    ai_cfg_path = ROOT / "data" / "ai_settings.json"
    backup = ai_cfg_path.read_bytes() if ai_cfg_path.exists() else None
    try:
        if ai_cfg_path.exists():
            ai_cfg_path.unlink()
        test_fastapi_full_lifecycle()
    finally:
        if backup is not None:
            ai_cfg_path.write_bytes(backup)
