from __future__ import annotations

from typing import Any

from core.adapters.base import AdapterInput, AdapterManifest, AdapterOutput, CapabilityAdapter
from core.models import EditAction

SHOT_RECIPES: dict[str, dict[str, Any]] = {
    "travel_cinematic": {
        "name": "旅拍电影推进",
        "description": "远景缓推定场 + 中景右摇叙事 + 柔和叠化衔接，适合雪山/海边/城市漫游",
        "scale_motion": {"远景": "zoom_in_slow", "中景": "pan_right", "特写": "zoom_out_slow"},
        "transition": "fade",
        "transition_duration": 0.5,
        "climax_speed": 1.05,
    },
    "food_explore": {
        "name": "探店美食快切",
        "description": "特写缓推突出食欲 + 紧凑 1.2x 节奏 + 硬切干脆利落，适合美食探店",
        "scale_motion": {"远景": "pan_left", "中景": "none", "特写": "zoom_in_slow"},
        "transition": "cut",
        "transition_duration": 0.3,
        "climax_speed": 1.2,
    },
    "daily_vlog": {
        "name": "生活记录轻叙事",
        "description": "克制运镜保留真实手持呼吸感，仅片头与收尾缓推/缓拉，适合校园与日常 Vlog",
        "scale_motion": {"远景": "zoom_in_slow", "中景": "none", "特写": "none"},
        "transition": "fade",
        "transition_duration": 0.35,
        "climax_speed": 1.0,
    },
    "hype_montage": {
        "name": "高燃节奏混剪",
        "description": "全片强推进感 + 丝滑推进转场 + 1.3x 高燃提速，适合运动与高光集锦",
        "scale_motion": {"远景": "zoom_in_slow", "中景": "zoom_in_slow", "特写": "pan_right"},
        "transition": "slide",
        "transition_duration": 0.35,
        "climax_speed": 1.3,
    },
    "docu_minimal": {
        "name": "极简纪实叙事",
        "description": "固定机位与微缓拉结合 + 闪黑章节停顿，适合访谈与深度纪实短片",
        "scale_motion": {"远景": "zoom_out_slow", "中景": "none", "特写": "none"},
        "transition": "fadeblack",
        "transition_duration": 0.45,
        "climax_speed": 1.0,
    },
}


class ShotRecipeAdapter(CapabilityAdapter):
    """[P0 · 镜头语言适配器] 借鉴 video-shotcraft，提供 5 套结构化镜头语法与推拉摇移运镜配方。"""

    def manifest(self) -> AdapterManifest:
        return AdapterManifest(
            adapter_id="shot_language.shotcraft",
            name="镜头语言与运镜配方适配器",
            category="shot_language",
            source_project="video-shotcraft",
            version="1.0.0",
            requires_network=False,
            requires_node=False,
            timeout_sec=5.0,
            supported_presets=list(SHOT_RECIPES.keys()),
        )

    def health_check(self) -> tuple[bool, str]:
        return True, f"已加载 {len(SHOT_RECIPES)} 套结构化镜头语言配方"

    def _infer_recipe_key(self, req: AdapterInput) -> str:
        explicit = str(req.params.get("recipe_name") or req.params.get("preset") or "").strip()
        if explicit in SHOT_RECIPES:
            return explicit
        text = (req.user_intent or "") + " " + str(req.context_10d.get("07_project_settings", {}).get("theme", ""))
        if any(k in text for k in ("探店", "美食", "咖啡", "餐厅")):
            return "food_explore"
        if any(k in text for k in ("高燃", "混剪", "卡点", "动感", "运动")):
            return "hype_montage"
        if any(k in text for k in ("纪实", "纪录片", "访谈")):
            return "docu_minimal"
        if any(k in text for k in ("日常", "校园", "生活", "vlog")):
            return "daily_vlog"
        return "travel_cinematic"

    def execute(self, req: AdapterInput) -> AdapterOutput:
        timeline = req.context_10d.get("03_timeline_structure", {}).get("main_video_track", [])
        if not timeline:
            return AdapterOutput(
                ok=False,
                adapter_id=self.manifest().adapter_id,
                summary="时间线暂无镜头，请先排片后再应用镜头语言配方。",
                warnings=["时间线为空"],
            )

        visual_map = {
            e["asset_id"]: e.get("shot_scale", "中景")
            for e in req.context_10d.get("02_visual_content_index", [])
        }
        recipe_key = self._infer_recipe_key(req)
        recipe = SHOT_RECIPES[recipe_key]
        scale_motion: dict[str, str] = recipe["scale_motion"]

        actions: list[dict[str, Any]] = []
        motion_count = 0
        for idx, c in enumerate(timeline):
            if c.get("locked"):
                continue
            cid = c["clip_id"]
            scale = visual_map.get(c["asset_id"], "中景")
            # 首镜优先赋予缓慢推进入场运镜，尾镜赋予缓慢拉远收尾运镜
            if idx == 0:
                motion = "zoom_in_slow"
            elif idx == len(timeline) - 1:
                motion = "zoom_out_slow"
            else:
                motion = scale_motion.get(scale, "none")

            if motion != c.get("camera_motion", "none"):
                actions.append(
                    EditAction.create(
                        "set_camera_motion",
                        f"第 {idx + 1} 镜（{scale}）配置运镜「{motion}」",
                        {"clip_id": cid, "camera_motion": motion},
                    ).__dict__
                )
                motion_count += 1

        # 统一接缝转场策略
        t_type = str(recipe["transition"])
        t_dur = float(recipe["transition_duration"])
        if len(timeline) >= 2:
            actions.append(
                EditAction.create(
                    "set_transition",
                    f"套用「{recipe['name']}」接缝转场策略（{t_type} / {t_dur}s）",
                    {"clip_id": "ALL", "transition": t_type, "duration": t_dur},
                ).__dict__
            )

        if float(recipe["climax_speed"]) != 1.0 and len(timeline) >= 3:
            mid_clip = timeline[len(timeline) // 2]
            if not mid_clip.get("locked"):
                actions.append(
                    EditAction.create(
                        "set_speed",
                        f"高潮段 {mid_clip['clip_id']} 节奏微调为 {recipe['climax_speed']}x",
                        {"clip_id": mid_clip["clip_id"], "speed": recipe["climax_speed"]},
                    ).__dict__
                )

        return AdapterOutput(
            ok=True,
            adapter_id=self.manifest().adapter_id,
            summary=f"已匹配「{recipe['name']}」镜头语言配方：为 {motion_count} 个镜头配置了推拉摇移运镜与接缝转场。",
            proposed_actions=actions,
            diagnostics={
                "recipe_key": recipe_key,
                "recipe": recipe,
                "available_recipes": {k: {"name": v["name"], "description": v["description"]} for k, v in SHOT_RECIPES.items()},
            },
        )
