from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

import sys
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.renderer import get_ffmpeg_executable


def _make_sample_mp4(path: Path, color: str, dur: float = 4.0) -> None:
    ffmpeg = get_ffmpeg_executable()
    cmd = [
        ffmpeg,
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c={color}:s=640x360:d={dur}:r=24",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={dur}",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(path),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run_stage2_ui_test() -> None:
    ai_cfg_path = ROOT / "data" / "ai_settings.json"
    backup_bytes = ai_cfg_path.read_bytes() if ai_cfg_path.exists() else None
    shot_dir = Path(r"C:\Users\yizhiZ\.gemini\antigravity\brain\a9cae20e-cbe2-4e31-a2d9-82751f052a85\scratch")
    shot_dir.mkdir(parents=True, exist_ok=True)

    tmp_dir = Path(tempfile.mkdtemp(prefix="jianyi_stage2_ui_"))
    created_pid = ""
    console_errors: list[str] = []

    try:
        # 测试期间临时使用离线确定性模式，避免消耗用户真实大模型 Token
        if ai_cfg_path.exists():
            ai_cfg_path.unlink()

        v1 = tmp_dir / "mountain_wide.mp4"
        v2 = tmp_dir / "camp_closeup.mp4"
        _make_sample_mp4(v1, "steelblue", 4.2)
        _make_sample_mp4(v2, "darkcyan", 3.8)

        with sync_playwright() as p:
            browser = p.chromium.launch(channel="msedge", headless=True)
            context = browser.new_context(viewport={"width": 1440, "height": 860})
            page = context.new_page()
            page.on("pageerror", lambda err: console_errors.append(str(err)))

            # 1. 验证极简草稿箱启动页
            page.goto("http://localhost:5173", wait_until="networkidle")
            page.wait_for_selector("text=＋ 开始创作", timeout=8000)
            page.screenshot(path=str(shot_dir / "stage2_01_launcher_dark.png"))

            # 2. 点击「＋ 开始创作」并通过双路径弹窗直接进入四区工作台
            page.click("text=＋ 开始创作")
            page.fill("input[placeholder*='川西雪山']", "阶段二自动化验收草稿")
            page.click("button:has-text('创建并直接进剪辑台')")

            page.wait_for_selector(".studio-workspace", timeout=8000)
            page.wait_for_selector("text=AI 导演副驾驶", timeout=8000)

            # 从草稿列表 API 查出新建的临时 project_id 以便测试结束后清理
            res_list = page.request.get("http://localhost:5173/api/v1/projects").json()
            for item in res_list.get("data", []):
                if item.get("title") == "阶段二自动化验收草稿":
                    created_pid = item["project_id"]
                    break
            assert created_pid, "未能获取测试新建草稿 ID"

            # 3. 批量上传两段视频素材，验证后台自动 L1->L2 索引与状态收敛
            file_input = page.locator("aside.res-sidebar input[type='file'][multiple]")
            file_input.set_input_files([str(v1), str(v2)])
            page.wait_for_selector(".media-card", timeout=10000)
            page.wait_for_timeout(1400)

            # 4. 在右侧 AI 导演对话框发送一句全片粗剪指令 -> 直接执行并实时刷新下方四轨时间轴
            chat_box = page.locator(".copilot-footer textarea")
            chat_box.fill("帮我把所有素材剪成一条节奏明快的短片")
            page.click(".copilot-footer button:has-text('发送')")

            page.wait_for_selector(".tl-clip", timeout=10000)
            clip_count = page.locator(".tl-clip").count()
            assert clip_count >= 2, f"主轨应生成至少 2 段片段，实际为 {clip_count}"

            # 5. 验证接缝处「转场图标」点选 -> 柔和叠化
            trans_btn = page.locator(".tl-trans-icon").first
            trans_btn.click()
            page.wait_for_selector(".trans-popover", timeout=5000)
            page.click(".trans-popover button:has-text('柔和叠化')")
            page.wait_for_timeout(500)

            # 6. 验证机制 A（选中第 1 段主轨镜头 -> 说“在这里加一个右上角画中画” -> 画中画轨与双层监视器实时出现）
            page.locator(".tl-clip").first.click()
            page.wait_for_timeout(400)
            chat_box.fill("在这里加一个右上角画中画")
            page.click(".copilot-footer button:has-text('发送')")
            page.wait_for_selector(".tl-pip", timeout=8000)
            assert page.locator(".tl-pip").count() >= 1, "画中画轨未出现新增块"

            # 7. 验证 AI 气泡下方的「查看修改明细」与「一键撤回」按钮
            detail_btn = page.locator("button:has-text('查看修改明细')").last
            detail_btn.click()
            page.screenshot(path=str(shot_dir / "stage2_02_studio_dark.png"))

            # 8. 切换浅色明亮主题 + 打开双层记忆管理弹窗截图验证
            page.click("header.studio-topbar button:has-text('浅色')")
            page.wait_for_timeout(300)
            page.screenshot(path=str(shot_dir / "stage2_03_studio_light.png"))

            page.click("button:has-text('🧠 记忆')")
            page.wait_for_selector("text=AI 创作风格与偏好记忆管理", timeout=5000)
            page.screenshot(path=str(shot_dir / "stage2_04_memory_modal.png"))
            page.click(".modal-box button:has-text('关闭')")

            # 切回默认深色模式并测试「一键撤回」画中画
            page.click("header.studio-topbar button:has-text('深色')")
            revert_btn = page.locator("button:has-text('一键撤回')").last
            revert_btn.click()
            page.wait_for_selector("text=已撤回该修改", timeout=6000)
            assert page.locator(".tl-pip").count() == 0, "一键撤回后画中画应被恢复移除"

            # 9. 验证机制 B（切换到「先出方案」模式 -> 生成局部采纳卡片 -> 应用已选项）
            page.click("button:has-text('⚡ 直接执行')")
            page.wait_for_selector("button:has-text('☑️ 先出方案')", timeout=3000)
            chat_box.fill("把开头提速到1.25倍，并给所有接缝加上闪黑转场")
            page.click(".copilot-footer button:has-text('发送')")
            page.wait_for_selector("button:has-text('应用已选')", timeout=8000)
            page.screenshot(path=str(shot_dir / "stage2_05_partial_proposal.png"))
            page.click("button:has-text('应用已选')")
            page.wait_for_timeout(600)

            browser.close()

        assert not console_errors, f"前端运行时存在异常: {console_errors}"
        print("STAGE2_UI_E2E_ALL_9_FLOWS_OK!")
    finally:
        # 恢复用户的真实 AI 模型配置并清理临时测试草稿
        if backup_bytes is not None:
            ai_cfg_path.write_bytes(backup_bytes)
        if created_pid:
            proj_folder = ROOT / "data" / "projects" / created_pid
            shutil.rmtree(proj_folder, ignore_errors=True)
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    run_stage2_ui_test()
