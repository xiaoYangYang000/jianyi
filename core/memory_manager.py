from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class UserPreferences:
    """
    跨项目长期有效的个人偏好（存储于 data/user_preferences.json）。
    注意：单个项目内的临时指令绝不会自动写入此处，仅当用户主动保存或提升为长期偏好时更新。
    """

    default_aspect_ratio: str = "9:16"
    default_subtitle_mode: str = "poetic"  # none / poetic / narration
    pacing_habit: str = "balanced"  # fast / balanced / slow
    transition_habit: str = "minimal"  # none / minimal / rich
    default_bgm_ducking: bool = True
    default_keep_original_audio: bool = True
    preferred_execution_mode: str = "auto"  # auto（单步快执+多步局部采纳） / propose（全部先预览确认）
    custom_rules: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "UserPreferences":
        return cls(
            default_aspect_ratio=str(raw.get("default_aspect_ratio", "9:16")),
            default_subtitle_mode=str(raw.get("default_subtitle_mode", "poetic")),
            pacing_habit=str(raw.get("pacing_habit", "balanced")),
            transition_habit=str(raw.get("transition_habit", "minimal")),
            default_bgm_ducking=bool(raw.get("default_bgm_ducking", True)),
            default_keep_original_audio=bool(raw.get("default_keep_original_audio", True)),
            preferred_execution_mode=str(raw.get("preferred_execution_mode", "auto")),
            custom_rules=list(raw.get("custom_rules", [])),
        )


@dataclass
class ProjectMemory:
    """
    当前剪辑工程专属的项目记忆与多轮 Copilot 对话上下文（存储于 projects/{pid}/project_memory.json）。
    允许用户随时在工作台查看、修改或删除。
    """

    style_constraints: list[str] = field(default_factory=list)
    pacing_note: str = ""
    transition_note: str = ""
    subtitle_note: str = ""
    rejected_suggestions: list[str] = field(default_factory=list)
    chat_messages: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "ProjectMemory":
        return cls(
            style_constraints=list(raw.get("style_constraints", [])),
            pacing_note=str(raw.get("pacing_note", "")),
            transition_note=str(raw.get("transition_note", "")),
            subtitle_note=str(raw.get("subtitle_note", "")),
            rejected_suggestions=list(raw.get("rejected_suggestions", [])),
            chat_messages=list(raw.get("chat_messages", [])),
        )

    def append_message(
        self,
        role: str,
        content: str,
        *,
        intent: str = "chat",
        mode: str = "executed",  # executed / proposal / qa / conflict
        actions: list[dict[str, Any]] | None = None,
        applied_summaries: list[str] | None = None,
        cascade_notes: list[str] | None = None,
        warnings: list[str] | None = None,
        version_before: int | None = None,
        version_after: int | None = None,
        state_revision: int | None = None,
    ) -> dict[str, Any]:
        msg = {
            "message_id": f"msg_{uuid.uuid4().hex[:8]}",
            "timestamp": time.strftime("%H:%M:%S"),
            "role": role,
            "content": content,
            "intent": intent,
            "mode": mode,
            "actions": list(actions or []),
            "applied_summaries": list(applied_summaries or []),
            "cascade_notes": list(cascade_notes or []),
            "warnings": list(warnings or []),
            "version_before": version_before,
            "version_after": version_after,
            "state_revision": state_revision,
            "reverted": False,
        }
        self.chat_messages.append(msg)
        if len(self.chat_messages) > 60:
            self.chat_messages = self.chat_messages[-60:]
        return msg

    def extract_project_constraint_from_text(self, user_text: str) -> list[str]:
        """从用户对话中自动识别当前项目的风格偏好约束（仅存入当前项目记忆，绝不污染全局用户偏好）。"""
        t = user_text.strip()
        added: list[str] = []
        rules_map = [
            (("不要太多转场", "少用转场", "不喜欢太多转场", "硬切为主"), "转场偏好：克制少转场，以干净硬切为主"),
            (("节奏快一点", "快节奏", "紧凑一点", "高燃快切"), "节奏偏好：整体偏快节奏、紧凑利落"),
            (("节奏慢一点", "舒缓", "温柔治愈"), "节奏偏好：舒缓平稳，保留画面呼吸感"),
            (("字幕简洁", "字幕少一点", "精简字幕"), "字幕偏好：极简短句风格，不堆砌长句"),
            (("不要字幕", "无字幕", "纯画面"), "字幕偏好：纯画面无字幕"),
            (("音乐小声", "背景音乐不要太抢", "BGM轻一点"), "音频偏好：压低背景音乐，开启人声闪避不抢戏"),
        ]
        for keywords, rule_desc in rules_map:
            if any(k in t for k in keywords) and rule_desc not in self.style_constraints:
                self.style_constraints.append(rule_desc)
                added.append(rule_desc)
        return added


def load_user_preferences(data_dir: Path) -> UserPreferences:
    p = data_dir / "user_preferences.json"
    if p.exists():
        try:
            return UserPreferences.from_dict(json.loads(p.read_text(encoding="utf-8")))
        except Exception:
            pass
    return UserPreferences()


def save_user_preferences(data_dir: Path, prefs: UserPreferences) -> UserPreferences:
    data_dir.mkdir(parents=True, exist_ok=True)
    p = data_dir / "user_preferences.json"
    p.write_text(json.dumps(prefs.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return prefs


def load_project_memory(project_dir: Path) -> ProjectMemory:
    p = project_dir / "project_memory.json"
    if p.exists():
        try:
            return ProjectMemory.from_dict(json.loads(p.read_text(encoding="utf-8")))
        except Exception:
            pass
    return ProjectMemory()


def save_project_memory(project_dir: Path, mem: ProjectMemory) -> ProjectMemory:
    project_dir.mkdir(parents=True, exist_ok=True)
    p = project_dir / "project_memory.json"
    p.write_text(json.dumps(mem.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return mem
