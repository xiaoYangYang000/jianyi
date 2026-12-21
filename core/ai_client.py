from __future__ import annotations

import base64
import json
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

from core.models import MediaAsset

_USAGE_LOCK = threading.Lock()
_USAGE_BUFFER: list[dict[str, Any]] = []


def _record_usage(kind: str, model: str, resp_json: dict[str, Any]) -> None:
    usage = resp_json.get("usage")
    if not isinstance(usage, dict):
        return
    p_tok = int(usage.get("prompt_tokens") or 0)
    c_tok = int(usage.get("completion_tokens") or 0)
    t_tok = int(usage.get("total_tokens") or (p_tok + c_tok))
    if t_tok <= 0:
        return
    with _USAGE_LOCK:
        _USAGE_BUFFER.append(
            {
                "kind": kind,
                "model": model,
                "prompt_tokens": p_tok,
                "completion_tokens": c_tok,
                "total_tokens": t_tok,
            }
        )


def consume_token_usage() -> list[dict[str, Any]]:
    """取出并清空最近一次接口调用期间累计的真实 Token 消耗记录。"""
    with _USAGE_LOCK:
        items = list(_USAGE_BUFFER)
        _USAGE_BUFFER.clear()
        return items

PROVIDER_PRESETS: dict[str, dict[str, str]] = {
    "硅基流动 SiliconFlow（视觉+语音+文本一站式）": {
        "base_url": "https://api.siliconflow.cn/v1",
        "chat_model": "Qwen/Qwen2.5-72B-Instruct",
        "vlm_model": "Qwen/Qwen2.5-VL-72B-Instruct",
        "asr_model": "FunAudioLLM/SenseVoiceSmall",
    },
    "通义千问 DashScope（阿里云）": {
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "chat_model": "qwen-plus",
        "vlm_model": "qwen-vl-max",
        "asr_model": "",
    },
    "OpenAI / 兼容中转站": {
        "base_url": "https://api.openai.com/v1",
        "chat_model": "gpt-4o-mini",
        "vlm_model": "gpt-4o-mini",
        "asr_model": "whisper-1",
    },
    "DeepSeek（文本编排与微调）": {
        "base_url": "https://api.deepseek.com/v1",
        "chat_model": "deepseek-chat",
        "vlm_model": "",
        "asr_model": "",
    },
    "自定义 OpenAI 兼容接口": {
        "base_url": "",
        "chat_model": "",
        "vlm_model": "",
        "asr_model": "",
    },
}


@dataclass
class AIConfig:
    """大模型配置（支持网页配置或环境变量读取）。"""

    api_key: str = ""
    base_url: str = "https://api.siliconflow.cn/v1"
    chat_model: str = "Qwen/Qwen2.5-72B-Instruct"
    vlm_model: str = "Qwen/Qwen2.5-VL-72B-Instruct"
    asr_model: str = "FunAudioLLM/SenseVoiceSmall"

    @classmethod
    def from_env(cls) -> "AIConfig":
        return cls(
            api_key=os.getenv("LLM_API_KEY", "").strip(),
            base_url=os.getenv("LLM_BASE_URL", "https://api.siliconflow.cn/v1").strip().rstrip("/"),
            chat_model=os.getenv("LLM_MODEL", "Qwen/Qwen2.5-72B-Instruct").strip(),
            vlm_model=os.getenv("VLM_MODEL", "Qwen/Qwen2.5-VL-72B-Instruct").strip(),
            asr_model=os.getenv("ASR_MODEL", "FunAudioLLM/SenseVoiceSmall").strip(),
        )

    @property
    def is_chat_ready(self) -> bool:
        return bool(self.api_key.strip() and self.base_url.strip() and self.chat_model.strip())

    @property
    def is_vlm_ready(self) -> bool:
        return bool(self.api_key.strip() and self.base_url.strip() and self.vlm_model.strip())

    @property
    def is_asr_ready(self) -> bool:
        return bool(self.api_key.strip() and self.base_url.strip() and self.asr_model.strip())


def _extract_json_block(text: str) -> dict[str, Any] | None:
    cleaned = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, re.DOTALL)
    if m:
        cleaned = m.group(1)
    try:
        return json.loads(cleaned)
    except Exception:
        return None


def chat_json(
    cfg: AIConfig | None,
    system_prompt: str,
    user_prompt: str,
    timeout: int = 45,
    temperature: float = 0.2,
) -> dict[str, Any] | None:
    active = cfg or AIConfig.from_env()
    if not active.is_chat_ready:
        return None

    url = f"{active.base_url.rstrip('/')}/chat/completions"
    try:
        resp = requests.post(
            url,
            headers={"Authorization": f"Bearer {active.api_key}", "Content-Type": "application/json"},
            json={
                "model": active.chat_model,
                "temperature": temperature,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            },
            timeout=timeout,
        )
        resp.raise_for_status()
        body = resp.json()
        _record_usage("chat", active.chat_model, body)
        return _extract_json_block(body["choices"][0]["message"]["content"])
    except Exception:
        return None


def test_ai_connection(cfg: AIConfig) -> tuple[bool, str]:
    if not cfg.is_chat_ready:
        return False, "请先填写 API Key、Base URL 和文本模型。"
    try:
        resp = requests.post(
            f"{cfg.base_url.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {cfg.api_key}", "Content-Type": "application/json"},
            json={"model": cfg.chat_model, "max_tokens": 16, "messages": [{"role": "user", "content": "回复OK"}]},
            timeout=20,
        )
        if resp.status_code != 200:
            return False, f"HTTP {resp.status_code}: {resp.text[:180]}"
        return True, f"连接成功！模型回复：{resp.json()['choices'][0]['message']['content'].strip()}"
    except Exception as exc:
        return False, f"连接失败：{exc}"


def analyze_asset_with_vlm(asset: MediaAsset, cfg: AIConfig | None, max_frames: int = 3) -> tuple[bool, str]:
    """调用 VLM 理解端侧压缩关键帧，输出画面摘要、标签与景别（远景/中景/特写）。"""
    active = cfg or AIConfig.from_env()
    if not active.is_vlm_ready or not asset.keyframes:
        return False, "未配置视觉模型，保留本地特征。"

    kfs = asset.keyframes
    selected = [kfs[int(i * len(kfs) / max_frames)] for i in range(max_frames)] if len(kfs) > max_frames else kfs

    parts: list[dict[str, Any]] = [
        {
            "type": "text",
            "text": (
                "你是移动影像内容理解助手。请根据实拍视频关键帧严格返回 JSON："
                '{"scene_summary":"25字以内描述拍了什么","visual_tags":["标签1","标签2","标签3"],'
                '"shot_scale":"远景|中景|特写"}。'
            ),
        }
    ]
    for kf in selected:
        p = Path(kf.image_path)
        if p.exists():
            b64 = base64.b64encode(p.read_bytes()).decode("ascii")
            parts.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})

    try:
        resp = requests.post(
            f"{active.base_url.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {active.api_key}", "Content-Type": "application/json"},
            json={"model": active.vlm_model, "temperature": 0.2, "messages": [{"role": "user", "content": parts}]},
            timeout=60,
        )
        resp.raise_for_status()
        body = resp.json()
        _record_usage("vlm", active.vlm_model, body)
        raw = body["choices"][0]["message"]["content"]
        parsed = _extract_json_block(raw) or {}
        summary = str(parsed.get("scene_summary", raw.strip()[:30])).strip()
        tags = [str(t).strip() for t in parsed.get("visual_tags", []) if str(t).strip()]
        scale = str(parsed.get("shot_scale", "中景")).strip()
        if scale not in ("远景", "中景", "特写"):
            scale = "中景"

        asset.scene_summary = summary
        asset.visual_tags = tags
        asset.shot_scale = scale
        for kf in asset.keyframes:
            kf.scene_summary = summary
            kf.visual_tags = tags
            kf.shot_scale = scale
        return True, summary
    except Exception as exc:
        return False, f"VLM 调用失败（已降级）：{exc}"


def transcribe_audio_file(audio_path: str | Path, cfg: AIConfig | None) -> tuple[bool, str]:
    active = cfg or AIConfig.from_env()
    if not active.is_asr_ready:
        return False, "未配置 ASR 语音模型。"
    apath = Path(audio_path)
    if not apath.exists():
        return False, f"音频文件不存在：{apath}"
    try:
        with apath.open("rb") as f:
            resp = requests.post(
                f"{active.base_url.rstrip('/')}/audio/transcriptions",
                headers={"Authorization": f"Bearer {active.api_key}"},
                data={"model": active.asr_model, "language": "zh"},
                files={"file": (apath.name, f, "audio/mpeg")},
                timeout=60,
            )
        resp.raise_for_status()
        text = str(resp.json().get("text", "")).strip()
        return (True, text) if text else (False, "未识别到清晰人声。")
    except Exception as exc:
        return False, f"ASR 失败：{exc}"
