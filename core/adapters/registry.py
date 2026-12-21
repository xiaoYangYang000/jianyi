from __future__ import annotations

import concurrent.futures
import time
from typing import Any

from core.adapters.base import AdapterCategory, AdapterInput, AdapterOutput, CapabilityAdapter


class AdapterRegistry:
    """
    第三方开源能力适配层注册中心：
    负责统一注册、健康检查、按类别查询、沙箱超时熔断与异常优雅降级，
    确保任何外部适配器故障绝不破坏 JianYi 核心剪辑闭环。
    """

    def __init__(self) -> None:
        self._adapters: dict[str, CapabilityAdapter] = {}

    def register(self, adapter: CapabilityAdapter) -> None:
        meta = adapter.manifest()
        self._adapters[meta.adapter_id] = adapter

    def unregister(self, adapter_id: str) -> None:
        self._adapters.pop(adapter_id, None)

    def get(self, adapter_id: str) -> CapabilityAdapter | None:
        return self._adapters.get(adapter_id)

    def list_all(self, category: AdapterCategory | None = None) -> list[dict[str, Any]]:
        """列出所有已注册适配器及其实时健康状态。"""
        items: list[dict[str, Any]] = []
        for adapter in self._adapters.values():
            meta = adapter.manifest()
            if category is not None and meta.category != category:
                continue
            try:
                healthy, detail = adapter.health_check()
            except Exception as exc:
                healthy, detail = False, f"健康检查异常：{exc}"
            row = meta.to_dict()
            row["healthy"] = healthy
            row["health_detail"] = detail
            items.append(row)
        return items

    def list_available(self, category: AdapterCategory | None = None) -> list[dict[str, Any]]:
        """仅返回当前健康可用的适配器列表（供 AI Copilot 路由使用）。"""
        return [item for item in self.list_all(category=category) if item.get("healthy")]

    def invoke(self, adapter_id: str, req: AdapterInput) -> AdapterOutput:
        """在超时与异常隔离沙箱中调用指定适配器，故障时返回优雅降级结果。"""
        adapter = self._adapters.get(adapter_id)
        if adapter is None:
            return AdapterOutput(
                ok=False,
                adapter_id=adapter_id,
                summary=f"适配器「{adapter_id}」尚未注册，已安全跳过。",
                warnings=[f"未找到适配器：{adapter_id}"],
                fallback_used=True,
            )

        meta = adapter.manifest()
        try:
            healthy, detail = adapter.health_check()
        except Exception as exc:
            healthy, detail = False, str(exc)

        if not healthy:
            return AdapterOutput(
                ok=False,
                adapter_id=adapter_id,
                summary=f"适配器「{meta.name}」当前环境未就绪（{detail}），已优雅降级。",
                warnings=[f"{meta.name} 不可用：{detail}"],
                fallback_used=True,
            )

        t0 = time.perf_counter()
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            fut = pool.submit(adapter.execute, req)
            try:
                out = fut.result(timeout=max(1.0, float(meta.timeout_sec)))
                out.elapsed_sec = round(time.perf_counter() - t0, 3)
                return out
            except concurrent.futures.TimeoutError:
                return AdapterOutput(
                    ok=False,
                    adapter_id=adapter_id,
                    summary=f"适配器「{meta.name}」执行超过 {meta.timeout_sec}s 已自动熔断，不影响主时间轴。",
                    warnings=[f"执行超时（>{meta.timeout_sec}s）"],
                    elapsed_sec=round(time.perf_counter() - t0, 3),
                    fallback_used=True,
                )
            except Exception as exc:
                return AdapterOutput(
                    ok=False,
                    adapter_id=adapter_id,
                    summary=f"适配器「{meta.name}」运行异常已隔离（{exc}），主工程不受影响。",
                    warnings=[str(exc)],
                    elapsed_sec=round(time.perf_counter() - t0, 3),
                    fallback_used=True,
                )


# 全局默认注册中心单例
default_adapter_registry = AdapterRegistry()
