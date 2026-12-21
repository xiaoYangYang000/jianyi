from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.adapters import (
    AdapterInput,
    AdapterManifest,
    AdapterOutput,
    AdapterRegistry,
    CapabilityAdapter,
)
from core.context_builder import build_10d_project_context
from core.edl_manager import EDLVersionManager, parse_nl_edit_actions, validate_edl
from core.memory_manager import ProjectMemory, UserPreferences
from core.models import (
    EDLProject,
    EditAction,
    MediaAsset,
    SUPPORTED_EDIT_ACTIONS,
    TimelineClip,
)


class _DummyStyleAdapter(CapabilityAdapter):
    def manifest(self) -> AdapterManifest:
        return AdapterManifest(
            adapter_id="visual_style.opuscar_test",
            name="测试风格适配器",
            category="visual_style",
            source_project="lemo-opuscar",
            timeout_sec=2.0,
            supported_presets=["cinematic_teal", "film_warm"],
        )

    def health_check(self) -> tuple[bool, str]:
        return True, "ready"

    def execute(self, req: AdapterInput) -> AdapterOutput:
        preset = str(req.params.get("style_id", "cinematic_teal"))
        act = EditAction.create(
            "apply_style_preset",
            f"通过适配器套用 {preset}",
            {"color_preset": preset, "j_cut_sec": 0.35},
        )
        return AdapterOutput(
            ok=True,
            adapter_id=self.manifest().adapter_id,
            summary=f"生成风格指令：{preset}",
            proposed_actions=[act.__dict__],
        )


class _BrokenAdapter(CapabilityAdapter):
    def manifest(self) -> AdapterManifest:
        return AdapterManifest(
            adapter_id="motion_effect.broken_test",
            name="异常隔离测试适配器",
            category="motion_effect",
            source_project="vibe-motion",
            timeout_sec=1.0,
        )

    def health_check(self) -> tuple[bool, str]:
        return True, "ready"

    def execute(self, req: AdapterInput) -> AdapterOutput:
        raise RuntimeError("模拟第三方渲染进程崩溃")


class _TimeoutAdapter(CapabilityAdapter):
    def manifest(self) -> AdapterManifest:
        return AdapterManifest(
            adapter_id="art_expression.slow_test",
            name="超时熔断测试适配器",
            category="art_expression",
            source_project="anidoodle",
            timeout_sec=1.0,
        )

    def health_check(self) -> tuple[bool, str]:
        return True, "ready"

    def execute(self, req: AdapterInput) -> AdapterOutput:
        time.sleep(2.2)
        return AdapterOutput(ok=True, adapter_id="art_expression.slow_test", summary="done")


def run_tests() -> None:
    # 1. 确认白名单包含 21 项受约束指令
    assert len(SUPPORTED_EDIT_ACTIONS) == 21
    assert "apply_style_preset" in SUPPORTED_EDIT_ACTIONS
    assert "set_camera_motion" in SUPPORTED_EDIT_ACTIONS
    assert "add_subtitle_item" in SUPPORTED_EDIT_ACTIONS

    # 2. 构造测试工程与统一执行引擎
    proj = EDLProject(
        project_id="proj_ext_test",
        title="扩展字段测试工程",
        assets=[
            MediaAsset("asset_01", "a1.mp4", "雪山远景.mp4", 8.0, 1920, 1080, 30.0, 1024),
            MediaAsset("asset_02", "a2.mp4", "营地特写.mp4", 6.0, 1920, 1080, 30.0, 1024),
        ],
        timeline=[
            TimelineClip("clip_01", "asset_01", 0.0, 3.0),
            TimelineClip("clip_02", "asset_02", 0.0, 3.0, locked=True),
        ],
    )
    assert validate_edl(proj) == []
    mgr = EDLVersionManager(proj)

    # 3. 自然语言解析与执行：画面风格 + J-Cut + 运镜（带锁保护校验）
    acts_style = parse_nl_edit_actions(mgr.current, "全片套用电影感青橙调色，并开启0.35秒J-Cut声画错位")
    assert len(acts_style) == 1 and acts_style[0].action_type == "apply_style_preset"
    p2, applied, warnings = mgr.apply_actions(acts_style, "应用电影风格")
    assert applied and not warnings
    assert p2.color_preset == "cinematic_teal"
    assert p2.j_cut_sec == 0.35

    acts_motion = parse_nl_edit_actions(mgr.current, "给全片加上缓慢推进运镜")
    assert len(acts_motion) == 1 and acts_motion[0].action_type == "set_camera_motion"
    p3, applied3, warnings3 = mgr.apply_actions(acts_motion, "全片缓推")
    assert applied3
    assert p3.timeline[0].camera_motion == "zoom_in_slow"
    assert p3.timeline[1].camera_motion == "none"  # clip_02 已锁定，必须跳过保护
    assert any("已锁定" in w for w in warnings3)

    # 4. 节拍对齐标记与鼓点缓存 + 10 维上下文透出
    p4, applied4, _ = mgr.apply_actions(
        [
            EditAction.create("trim_clip", "吸附鼓点", {"clip_id": "clip_01", "in_sec": 0.0, "out_sec": 2.4, "beat_aligned": True}),
            EditAction.create("update_project_settings", "写入鼓点", {"beat_times_sec": [0.6, 1.2, 1.8, 2.4]}),
        ],
        "鼓点卡点",
    )
    assert applied4
    assert p4.timeline[0].beat_aligned is True
    assert p4.beat_times_sec == [0.6, 1.2, 1.8, 2.4]

    ctx = build_10d_project_context(p4, {"entries": [], "summary": {}}, ProjectMemory(), UserPreferences())
    assert ctx["07_project_settings"]["color_preset"] == "cinematic_teal"
    assert ctx["07_project_settings"]["j_cut_sec"] == 0.35
    assert ctx["04_audio_semantics"]["beat_count"] == 4
    assert ctx["06_effects_and_params"][0]["camera_motion"] == "zoom_in_slow"

    # 5. 回滚事务验证：一键回退到 v1 应完整恢复默认风格与运镜
    p_back = mgr.rollback(1)
    assert p_back.color_preset == "none"
    assert p_back.j_cut_sec == 0.0
    assert p_back.timeline[0].camera_motion == "none"

    # 6. 验证 AdapterRegistry 正常执行、异常隔离与超时熔断
    reg = AdapterRegistry()
    reg.register(_DummyStyleAdapter())
    reg.register(_BrokenAdapter())
    reg.register(_TimeoutAdapter())
    assert len(reg.list_available()) == 3

    inp = AdapterInput(
        project_id=proj.project_id,
        state_revision=mgr.current.state_revision,
        context_10d=ctx,
        user_intent="套用胶片暖调",
        params={"style_id": "film_warm"},
    )
    out_ok = reg.invoke("visual_style.opuscar_test", inp)
    assert out_ok.ok and len(out_ok.proposed_actions) == 1
    # 将适配器产物直接交给统一执行引擎落地
    domain_acts = [EditAction(**a) for a in out_ok.proposed_actions]
    p_from_adapter, applied_a, _ = mgr.apply_actions(domain_acts, "适配器指令执行")
    assert applied_a and p_from_adapter.color_preset == "film_warm"

    out_err = reg.invoke("motion_effect.broken_test", inp)
    assert not out_err.ok and out_err.fallback_used is True

    out_to = reg.invoke("art_expression.slow_test", inp)
    assert not out_to.ok and out_to.fallback_used is True and "超时" in out_to.summary

    # 7. 验证老草稿（珠穆朗玛峰）向后兼容加载无报错
    old_state = ROOT / "data" / "projects" / "proj_3a2caa1f" / "state.json"
    if old_state.exists():
        from backend.storage import ProjectStore
        from core.models import VALID_COLOR_PRESETS
        loaded, _ = ProjectStore("proj_3a2caa1f").load_project_and_meta()
        assert loaded.color_preset in VALID_COLOR_PRESETS
        assert 0.0 <= loaded.j_cut_sec <= 1.0

    print("ENGINE_EXTENSIONS_AND_ADAPTER_BASE_ALL_7_CHECKS_OK!")


if __name__ == "__main__":
    run_tests()
