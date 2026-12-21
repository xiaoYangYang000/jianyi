from __future__ import annotations

from core.adapters.beat_sync_adapter import BeatSyncAdapter
from core.adapters.continuity_adapter import ContinuityAuditAdapter
from core.adapters.doodle_card_adapter import DoodleCardAdapter
from core.adapters.motion_overlay_adapter import MotionOverlayAdapter
from core.adapters.registry import AdapterRegistry, default_adapter_registry
from core.adapters.shot_recipe_adapter import ShotRecipeAdapter
from core.adapters.style_preset_adapter import StylePresetAdapter


def register_builtin_adapters(registry: AdapterRegistry | None = None) -> AdapterRegistry:
    """将简忆 6 大内置开源能力适配器按标准协议注册至注册中心。"""
    reg = registry or default_adapter_registry
    for cls in (
        BeatSyncAdapter,
        ShotRecipeAdapter,
        StylePresetAdapter,
        ContinuityAuditAdapter,
        MotionOverlayAdapter,
        DoodleCardAdapter,
    ):
        reg.register(cls())
    return reg
