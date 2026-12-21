from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class PipelineMetricsTracker:
    """[B14] 端云流量、各阶段耗时、片段缓存命中率与真实 Token 消耗统计。"""

    stage_latencies_sec: dict[str, float] = field(default_factory=dict)
    bandwidth_stats: dict[str, Any] = field(default_factory=dict)
    render_history: list[dict[str, Any]] = field(default_factory=list)
    token_calls: list[dict[str, Any]] = field(default_factory=list)

    def record_stage(self, stage_name: str, elapsed_sec: float) -> None:
        self.stage_latencies_sec[stage_name] = round(float(elapsed_sec), 3)

    def record_render(self, render_info: dict[str, Any]) -> None:
        self.render_history.append(
            {
                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                **render_info,
            }
        )

    def record_tokens(self, stage: str, usage_items: list[dict[str, Any]]) -> None:
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        for item in usage_items:
            self.token_calls.append({"timestamp": ts, "stage": stage, **item})

    def to_dict(self) -> dict[str, Any]:
        total_clips = sum(int(r.get("clip_count", 0)) for r in self.render_history)
        total_hits = sum(int(r.get("cache_hits", 0)) for r in self.render_history)
        hit_rate = round((total_hits / total_clips) * 100.0, 1) if total_clips > 0 else 0.0

        prompt_tok = sum(int(c.get("prompt_tokens", 0)) for c in self.token_calls)
        comp_tok = sum(int(c.get("completion_tokens", 0)) for c in self.token_calls)
        total_tok = sum(int(c.get("total_tokens", 0)) for c in self.token_calls)
        # 按主流国产多模态/文本 API 均价 ¥2.0 / 百万 Tokens 估算人民币成本
        est_cost_cny = round((total_tok / 1_000_000.0) * 2.0, 4)

        return {
            "bandwidth_stats": self.bandwidth_stats,
            "stage_latencies_sec": self.stage_latencies_sec,
            "render_runs": len(self.render_history),
            "clip_cache_hit_rate_percent": hit_rate,
            "render_history": self.render_history,
            "token_usage": {
                "api_calls": len(self.token_calls),
                "prompt_tokens": prompt_tok,
                "completion_tokens": comp_tok,
                "total_tokens": total_tok,
                "estimated_cost_cny": est_cost_cny,
                "recent_calls": self.token_calls[-10:],
            },
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PipelineMetricsTracker":
        tu = data.get("token_usage") or {}
        calls = list(data.get("token_calls") or tu.get("recent_calls") or [])
        return cls(
            stage_latencies_sec=dict(data.get("stage_latencies_sec", {})),
            bandwidth_stats=dict(data.get("bandwidth_stats", {})),
            render_history=list(data.get("render_history", [])),
            token_calls=calls,
        )

    def save(self, path: str | Path) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        payload = self.to_dict()
        payload["token_calls"] = self.token_calls
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return p
