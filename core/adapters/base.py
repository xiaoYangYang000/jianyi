from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

AdapterCategory = Literal[
    "audio_rhythm",   # 音频节奏（适配 pdoom-video）
    "shot_language",  # 镜头语言（适配 video-shotcraft）
    "visual_style",   # 画面风格（适配 lemo-opuscar）
    "smart_editing",  # 智能剪辑与连续性自检（适配 onetake）
    "motion_effect",  # 动态特效（适配 vibe-motion）
    "art_expression", # 艺术表现（适配 anidoodle）
]


@dataclass
class AdapterManifest:
    """第三方能力适配器自描述清单（供 AI Copilot 路由与前端工作台动态展示）。"""

    adapter_id: str
    name: str
    category: AdapterCategory
    source_project: str
    version: str = "1.0.0"
    requires_network: bool = False
    requires_node: bool = False
    timeout_sec: float = 15.0
    supported_presets: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AdapterInput:
    """标准只读输入载荷（由 JianYi 工程理解系统组装，严禁适配器直接改写工程文件）。"""

    project_id: str
    state_revision: int
    context_10d: dict[str, Any]
    user_intent: str
    params: dict[str, Any] = field(default_factory=dict)
    workspace_temp_dir: str = ""


@dataclass
class GeneratedAssetArtifact:
    """适配器生成的独立媒体/覆盖层资产（如手绘片头、透明动效层、节拍数据）。"""

    artifact_type: Literal["video_clip", "overlay_webm", "lut_filter", "audio_beats"]
    file_path: str
    duration_sec: float = 0.0
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AdapterOutput:
    """标准统一输出载荷（交给 JianYi 统一执行引擎校验与事务落盘）。"""

    ok: bool
    adapter_id: str
    summary: str
    proposed_actions: list[dict[str, Any]] = field(default_factory=list)
    artifacts: list[GeneratedAssetArtifact] = field(default_factory=list)
    diagnostics: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    elapsed_sec: float = 0.0
    fallback_used: bool = False

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["artifacts"] = [a.to_dict() for a in self.artifacts]
        return d


class CapabilityAdapter(ABC):
    """所有第三方开源能力适配器的统一抽象基类。"""

    @abstractmethod
    def manifest(self) -> AdapterManifest:
        """返回适配器元数据清单。"""

    @abstractmethod
    def health_check(self) -> tuple[bool, str]:
        """检查外部依赖（如 FFmpeg / OpenCV / Node / 外部权重）是否就绪。"""

    @abstractmethod
    def execute(self, req: AdapterInput) -> AdapterOutput:
        """执行能力计算，仅返回标准 EditAction / Artifact / Diagnostics。"""
