from core.adapters.base import (
    AdapterCategory,
    AdapterInput,
    AdapterManifest,
    AdapterOutput,
    CapabilityAdapter,
    GeneratedAssetArtifact,
)
from core.adapters.bootstrap import register_builtin_adapters
from core.adapters.registry import AdapterRegistry, default_adapter_registry

# 默认自动装配 6 大内置能力适配器（元数据轻量注册，执行时按需懒加载）
register_builtin_adapters(default_adapter_registry)

__all__ = [
    "AdapterCategory",
    "AdapterInput",
    "AdapterManifest",
    "AdapterOutput",
    "CapabilityAdapter",
    "GeneratedAssetArtifact",
    "AdapterRegistry",
    "default_adapter_registry",
    "register_builtin_adapters",
]
