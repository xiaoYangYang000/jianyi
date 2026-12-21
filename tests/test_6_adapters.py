from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from backend.main import app
from core.renderer import get_ffmpeg_executable


def _make_sample_mp4(path: Path, color: str, dur: float = 5.5) -> None:
    ff = get_ffmpeg_executable()
    subprocess.run(
        [
            ff, "-y",
            "-f", "lavfi", "-i", f"color=c={color}:s=640x360:d={dur}:r=25",
            "-f", "lavfi", "-i", f"sine=frequency=440:duration={dur}",
            "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest", str(path),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )


def _make_drum_bgm_wav(path: Path, bpm: float = 120.0, dur_sec: float = 10.0) -> None:
    """合成带明显 120 BPM 重拍脉冲的测试 WAV BGM，验证真实鼓点检测。"""
    sr = 22050
    n = int(sr * dur_sec)
    t = np.arange(n, dtype=np.float32) / sr
    sig = 0.04 * np.sin(2 * np.pi * 220 * t)
    step = 60.0 / bpm
    bt = 0.5
    while bt < dur_sec - 0.1:
        idx = int(bt * sr)
        pulse_len = min(int(0.08 * sr), n - idx)
        if pulse_len > 0:
            env = np.exp(-np.linspace(0, 6, pulse_len))
            sig[idx : idx + pulse_len] += 0.85 * env * np.sin(2 * np.pi * 90 * np.arange(pulse_len) / sr)
        bt += step
    pcm16 = np.clip(sig * 32767.0, -32767, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm16.tobytes())


def run_6_adapters_test() -> None:
    ai_cfg = ROOT / "data" / "ai_settings.json"
    backup = ai_cfg.read_bytes() if ai_cfg.exists() else None
    tmp = Path(tempfile.mkdtemp(prefix="jianyi_6adapters_"))
    client = TestClient(app)
    pid = ""

    try:
        if ai_cfg.exists():
            ai_cfg.unlink()

        # 1. 验证 GET /api/v1/adapters 返回全部 6 个健康适配器
        r_list = client.get("/api/v1/adapters")
        assert r_list.status_code == 200
        adapters = r_list.json()["data"]["adapters"]
        assert len(adapters) == 6
        assert all(a["healthy"] is True for a in adapters)

        # 2. 创建项目 + 上传素材 + 排初剪
        r_create = client.post(
            "/api/v1/projects",
            json={"title": "六大适配器实测", "theme": "旅行记录", "aspect_ratio": "9:16", "target_duration_sec": 12},
        )
        assert r_create.status_code == 200
        pid = r_create.json()["data"]["project_id"]

        v1 = tmp / "snow.mp4"
        v2 = tmp / "camp.mp4"
        _make_sample_mp4(v1, "steelblue", 5.5)
        _make_sample_mp4(v2, "seagreen", 5.5)

        with v1.open("rb") as f1, v2.open("rb") as f2:
            r_up = client.post(
                f"/api/v1/projects/{pid}/assets/upload",
                data={"kind": "video", "auto_index": "false"},
                files=[("files", ("snow.mp4", f1, "video/mp4")), ("files", ("camp.mp4", f2, "video/mp4"))],
            )
            assert r_up.status_code == 200

        # 手动添加 2 段主轨片段（其中 clip_01 长达 4.8s 用于触发连贯性防呆板检测）
        r_add = client.post(
            f"/api/v1/projects/{pid}/edl/actions/apply",
            json={
                "instruction": "初始化两段测试主轨",
                "actions": [
                    {"action_type": "add_clip", "description": "加第1段", "params": {"asset_id": "asset_01", "in_sec": 0.0, "out_sec": 4.8}},
                    {"action_type": "add_clip", "description": "加第2段", "params": {"asset_id": "asset_02", "in_sec": 0.0, "out_sec": 3.0}},
                ],
            },
        )
        assert r_add.status_code == 200

        # 3. [P1 onetake] 连贯性体检：捕获 4.8s 静态呆板镜头并生成修复建议
        r_qa = client.post(
            f"/api/v1/projects/{pid}/adapters/smart_editing.onetake/invoke",
            json={"user_intent": "做一下连贯性体检", "auto_apply": False},
        )
        assert r_qa.status_code == 200
        qa_out = r_qa.json()["data"]["adapter_output"]
        assert qa_out["ok"] is True
        assert qa_out["diagnostics"]["issues_count"] >= 1
        assert len(qa_out["proposed_actions"]) >= 1

        # 4. [P0 pdoom-video] 无 BGM 场景优雅降级 → 再上传真实 BGM 验证鼓点识别
        r_beat_nobgm = client.post(
            f"/api/v1/projects/{pid}/adapters/audio_rhythm.pdoom/invoke",
            json={"user_intent": "按节奏卡点", "auto_apply": True},
        )
        assert r_beat_nobgm.status_code == 200
        b_out1 = r_beat_nobgm.json()["data"]["adapter_output"]
        assert b_out1["ok"] is True and b_out1["fallback_used"] is True
        assert b_out1["diagnostics"]["source_mode"] == "virtual_bpm_grid"

        bgm_wav = tmp / "drum_120bpm.wav"
        _make_drum_bgm_wav(bgm_wav, bpm=120.0, dur_sec=10.0)
        with bgm_wav.open("rb") as fb:
            r_bgm = client.post(
                f"/api/v1/projects/{pid}/assets/upload",
                data={"kind": "bgm", "auto_index": "false"},
                files=[("files", ("drum_120bpm.wav", fb, "audio/wav"))],
            )
            assert r_bgm.status_code == 200

        r_beat_real = client.post(
            f"/api/v1/projects/{pid}/adapters/audio_rhythm.pdoom/invoke",
            json={"user_intent": "按 BGM 真实鼓点卡点", "auto_apply": True},
        )
        assert r_beat_real.status_code == 200
        b_out2 = r_beat_real.json()["data"]["adapter_output"]
        assert b_out2["ok"] is True and b_out2["fallback_used"] is False
        assert b_out2["diagnostics"]["source_mode"] == "bgm_beats"
        assert b_out2["diagnostics"]["beat_count"] >= 5

        # 5. [P0 video-shotcraft] 镜头语言配方 + [P1 lemo-opuscar] 画面风格
        r_shot = client.post(
            f"/api/v1/projects/{pid}/adapters/shot_language.shotcraft/invoke",
            json={"user_intent": "套用旅拍电影推进配方", "auto_apply": True},
        )
        assert r_shot.status_code == 200
        assert r_shot.json()["data"]["edl"]["timeline"][0]["camera_motion"] == "zoom_in_slow"

        r_style = client.post(
            f"/api/v1/projects/{pid}/adapters/visual_style.opuscar/invoke",
            json={"user_intent": "胶片暖调风格", "auto_apply": True},
        )
        assert r_style.status_code == 200
        assert r_style.json()["data"]["edl"]["color_preset"] == "film_warm"

        # 6. [P2 vibe-motion] 动态花字特效
        r_mot = client.post(
            f"/api/v1/projects/{pid}/adapters/motion_effect.vibemotion/invoke",
            json={"user_intent": "影院标题", "params": {"text": "雪山行记"}, "auto_apply": True},
        )
        assert r_mot.status_code == 200
        assert len(r_mot.json()["data"]["adapter_output"]["artifacts"]) == 1

        # 7. [P2 anidoodle] 通过 AI 导演自然语言对话触发生成手绘动画片头 MP4 → 自动入库上轨 → 一键撤回！
        r_chat = client.post(
            f"/api/v1/projects/{pid}/copilot/chat",
            json={"message": "帮我生成一个手绘片头插在开头", "execution_mode": "auto"},
        )
        assert r_chat.status_code == 200
        chat_data = r_chat.json()["data"]
        assert chat_data["message"]["mode"] == "executed"
        assert len(chat_data["edl"]["timeline"]) == 3  # 原本 2 段 + 新插入的手绘片头 = 3 段
        assert "手绘片头" in chat_data["edl"]["timeline"][0]["asset_name"]

        # 一键撤回手绘片头
        msg_id = chat_data["message"]["message_id"]
        r_rev = client.post(f"/api/v1/projects/{pid}/copilot/revert/{msg_id}")
        assert r_rev.status_code == 200
        assert len(r_rev.json()["data"]["edl"]["timeline"]) == 2

        print("ALL_6_ADAPTERS_AND_COPILOT_ROUTING_OK!")
    finally:
        if pid:
            client.delete(f"/api/v1/projects/{pid}")
        if backup is not None:
            ai_cfg.write_bytes(backup)
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    run_6_adapters_test()
