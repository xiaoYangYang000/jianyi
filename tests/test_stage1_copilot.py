from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from backend.main import app
from backend.storage import AI_SETTINGS_PATH, load_global_preferences
from core.renderer import get_ffmpeg_executable


def _make_tiny_mp4(path: Path, color: str, dur: float = 4.0) -> Path:
    ff = get_ffmpeg_executable()
    subprocess.run(
        [
            ff, "-y",
            "-f", "lavfi", "-i", f"testsrc=size=320x240:rate=15,drawbox=x=0:y=0:w=80:h=80:color={color}@0.8:t=fill",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100",
            "-t", str(dur),
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
            "-c:a", "aac", "-shortest",
            str(path),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return path


def run_stage1_tests() -> None:
    # 临时遮蔽真实云端 API Key，确保测试快速确定性且零 Token 消耗（同时测试离线兜底与完整四层逻辑）
    saved_ai_bytes = AI_SETTINGS_PATH.read_bytes() if AI_SETTINGS_PATH.exists() else None
    if AI_SETTINGS_PATH.exists():
        AI_SETTINGS_PATH.unlink()

    client = TestClient(app)
    tmp_dir = ROOT / "data" / "_tmp_stage1_test"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    v1 = _make_tiny_mp4(tmp_dir / "clip_a.mp4", "blue", 4.5)
    v2 = _make_tiny_mp4(tmp_dir / "clip_b.mp4", "orange", 5.0)

    pid = ""
    try:
        # 1. 创建项目并验证初始状态
        r = client.post("/api/v1/projects", json={
            "title": "Stage1 Copilot 四层测试",
            "theme": "旅行记录",
            "aspect_ratio": "9:16",
            "target_duration_sec": 10.0,
            "generate_shot_plan": False,
        })
        assert r.status_code == 200, r.text
        pid = r.json()["data"]["project_id"]

        # 2. 上传 2 段视频（自动触发后台 L2 索引 TestClient 下同步执行完毕）
        with v1.open("rb") as f1, v2.open("rb") as f2:
            ru = client.post(
                f"/api/v1/projects/{pid}/assets/upload",
                files=[("files", ("clip_a.mp4", f1, "video/mp4")), ("files", ("clip_b.mp4", f2, "video/mp4"))],
                data={"kind": "video", "auto_index": "true"},
            )
        assert ru.status_code == 200, ru.text

        # 3. 检查 10 维统一上下文与 L2 多模态索引
        rc = client.get(f"/api/v1/projects/{pid}/context")
        assert rc.status_code == 200, rc.text
        ctx_data = rc.json()["data"]
        assert ctx_data["ai_perception_state"] == "synced"
        assert ctx_data["index_summary"]["level_counts"].get("L2", 0) == 2
        ctx_10d = ctx_data["context_10d"]
        assert len(ctx_10d) == 10, f"Expected 10 dimensions, got {list(ctx_10d.keys())}"

        # 4. QA 检索提问（触发 L3 按需特征并验证不修改时间轴）
        rq = client.post(f"/api/v1/projects/{pid}/copilot/chat", json={
            "message": "帮我看看哪些素材最适合做开场？",
        })
        assert rq.status_code == 200
        assert rq.json()["data"]["message"]["mode"] == "qa"

        # 5. Copilot 一键全素材交叉起片 + 自动提取项目风格记忆（不污染全局偏好）
        prefs_before = load_global_preferences().custom_rules[:]
        rf = client.post(f"/api/v1/projects/{pid}/copilot/chat", json={
            "message": "把全部素材剪成10秒短片，不要太多转场",
        })
        assert rf.status_code == 200, rf.text
        edl = rf.json()["data"]["edl"]
        assert len(edl["timeline"]) >= 2
        rev_after_cut = edl["state_revision"]

        mem_res = client.get(f"/api/v1/projects/{pid}/memory").json()["data"]
        assert any("转场偏好" in s for s in mem_res["style_constraints"])
        assert load_global_preferences().custom_rules == prefs_before, "项目临时要求不应污染全局偏好！"

        # 6. 机制 A：实时同步 ui_state（选中第 2 个镜头），然后用指代词“把它缩短到 1.5 秒”
        second_cid = edl["timeline"][1]["clip_id"]
        rs = client.post(f"/api/v1/projects/{pid}/ui-state", json={
            "playhead_sec": 2.5,
            "selected_type": "clip",
            "selected_id": second_cid,
            "manual_op_note": f"用户在时间轴选中了 {second_cid}",
        })
        assert rs.status_code == 200

        re_trim = client.post(f"/api/v1/projects/{pid}/copilot/chat", json={
            "message": "把它缩短到1.5秒",
            "base_revision": rev_after_cut,
            "execution_mode": "auto",
        })
        assert re_trim.status_code == 200, re_trim.text
        trim_data = re_trim.json()["data"]
        assert trim_data["message"]["mode"] == "executed"
        c2_now = next(c for c in trim_data["edl"]["timeline"] if c["clip_id"] == second_cid)
        assert abs(c2_now["effective_duration"] - 1.5) <= 0.15

        # 7. 添加绑定在 second_cid 上的画中画 + 转场（用于测试工程依赖级联清理与原子回滚！）
        ra_pip = client.post(f"/api/v1/projects/{pid}/edl/actions/apply", json={
            "instruction": "添加锚定画中画与转场",
            "actions": [
                {
                    "action_type": "add_pip",
                    "description": f"添加绑定在 {second_cid} 上的右上角画中画",
                    "params": {"asset_id": "asset_02", "timeline_start_sec": 1.5, "duration_sec": 2.0, "position": "top-right", "anchor_clip_id": second_cid},
                },
                {
                    "action_type": "set_transition",
                    "description": "设置闪黑转场",
                    "params": {"clip_id": "ALL", "transition": "fadeblack", "duration": 0.4},
                },
            ],
        })
        assert ra_pip.status_code == 200, ra_pip.text
        edl_with_pip = ra_pip.json()["data"]["edl"]
        assert len(edl_with_pip["pip_clips"]) == 1
        cur_rev = edl_with_pip["state_revision"]

        # 8. 乐观锁冲突测试：传入过期 base_revision = 1，必须拦截直接执行并转为 conflict 方案卡片！
        r_conflict = client.post(f"/api/v1/projects/{pid}/copilot/chat", json={
            "message": "把第1段缩短到1.2秒",
            "base_revision": 1,  # 故意过期！
            "execution_mode": "auto",
        })
        assert r_conflict.status_code == 200
        assert r_conflict.json()["data"]["message"]["mode"] == "conflict"

        # 9. 机制 B：方案卡片单项重生成 + 局部采纳应用
        conflict_msg_id = r_conflict.json()["data"]["message"]["message_id"]
        r_regen = client.post(f"/api/v1/projects/{pid}/copilot/regenerate-item", json={
            "message_id": conflict_msg_id,
            "action_index": 0,
            "user_hint": "再短一点点",
        })
        assert r_regen.status_code == 200
        regen_act = r_regen.json()["data"]["regenerated_action"]

        r_partial = client.post(f"/api/v1/projects/{pid}/copilot/apply-partial", json={
            "message_id": conflict_msg_id,
            "base_revision": cur_rev,
            "actions": [regen_act],
        })
        assert r_partial.status_code == 200, r_partial.text
        cur_rev = r_partial.json()["data"]["state_revision"]

        # 10. 依赖级联清理 + 一键原子撤回测试：删除 second_cid，验证锚定在它上面的画中画被自动级联清理；撤回后镜头和画中画一起无损复活！
        idx_second = next(i for i, c in enumerate(r_partial.json()["data"]["edl"]["timeline"]) if c["clip_id"] == second_cid) + 1
        r_del = client.post(f"/api/v1/projects/{pid}/copilot/chat", json={
            "message": f"删除第{idx_second}镜",
            "base_revision": cur_rev,
            "execution_mode": "auto",
        })
        assert r_del.status_code == 200, r_del.text
        del_data = r_del.json()["data"]
        assert del_data["message"]["mode"] == "executed"
        assert all(c["clip_id"] != second_cid for c in del_data["edl"]["timeline"])
        assert len(del_data["edl"]["pip_clips"]) == 0, "锚定在被删镜头上的画中画应被级联清理！"
        assert any("级联清理" in n for n in del_data["message"]["cascade_notes"])

        # 一键撤回该条删除消息 -> 镜头与画中画双双复活！
        del_msg_id = del_data["message"]["message_id"]
        r_rev = client.post(f"/api/v1/projects/{pid}/copilot/revert/{del_msg_id}")
        assert r_rev.status_code == 200, r_rev.text
        rev_edl = r_rev.json()["data"]["edl"]
        assert any(c["clip_id"] == second_cid for c in rev_edl["timeline"]), "主轨镜头应无损恢复！"
        assert len(rev_edl["pip_clips"]) == 1, "级联删除的画中画也应随原子快照一起无损恢复！"

        print("STAGE1_COPILOT_ALL_10_CHECKS_OK!")
    finally:
        if pid:
            client.delete(f"/api/v1/projects/{pid}")
        if saved_ai_bytes is not None:
            AI_SETTINGS_PATH.write_bytes(saved_ai_bytes)
        import shutil
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    run_stage1_tests()
