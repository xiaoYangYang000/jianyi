from __future__ import annotations

import json
import uuid

from core.ai_client import AIConfig, chat_json
from core.models import MediaAsset, ShotPlanItem

_DEFAULT_PLANS: dict[str, list[tuple[str, str, float]]] = {
    "旅行记录": [
        ("远景", "目的地地标或街景全景，交代出发环境", 3.5),
        ("中景", "沿途行走、交通工具或同行互动画面", 3.5),
        ("特写", "当地特色美食、文创或光影细节", 3.0),
        ("远景", "打卡点慢摇全景（如日落、海边或建筑）", 4.0),
        ("中景", "回程或收尾感想镜头", 2.5),
    ],
    "美食探店": [
        ("远景", "店铺门头与街道环境，交代店面氛围", 3.0),
        ("中景", "店内整体装修、光线与座位环境", 3.5),
        ("特写", "招牌饮品或菜品近景特写（摆盘/制作细节）", 3.5),
        ("中景", "品尝瞬间与真实评价反应", 3.5),
        ("特写", "菜单/价格或收尾空镜", 2.5),
    ],
    "日常生活": [
        ("远景", "校园/生活场景环境全景交代", 3.0),
        ("中景", "学习、社团、聚会或日常活动主体过程", 4.0),
        ("特写", "桌面物品、美食或手部动作特写", 3.0),
        ("中景", "傍晚或结束时的氛围收尾画面", 3.0),
    ],
}


def generate_shot_checklist_with_source(
    theme: str,
    title: str,
    target_duration_sec: float = 20.0,
    user_hint: str = "",
    ai_config: AIConfig | None = None,
    previous_descriptions: list[str] | None = None,
    regenerate: bool = False,
) -> tuple[list[ShotPlanItem], bool]:
    """生成拍前场景镜头清单，返回 (清单列表, 是否由真实大模型生成)。"""
    shot_cnt = 6 if target_duration_sec <= 25 else 8
    max_per_shot = max(5.0, min(12.0, round(target_duration_sec / 4.5, 1)))
    avoid_clause = (
        f"请换一套与上次明显不同的拍摄视角和画面构思，避免重复以下旧建议：{previous_descriptions[:6]}。"
        if regenerate and previous_descriptions
        else ""
    )
    system_prompt = (
        f"你是移动短视频拍摄策划助手。请严格围绕用户的项目标题「{title}」、主题「{theme}」和目标总时长 {target_duration_sec} 秒，"
        f"输出 {shot_cnt} 条分镜拍摄清单 JSON："
        '{"shots":[{"shot_scale":"远景|中景|特写","description":"22字以内具体拍摄建议","suggested_sec":4.0}]}。'
        f"要求：1) 远景/中景/特写搭配合理；2) 所有 suggested_sec 之和应尽量接近 {target_duration_sec} 秒；"
        f"3) 适合大学生用手机随手拍摄。{avoid_clause}"
    )
    payload = {
        "title": title,
        "theme": theme,
        "target_duration_sec": target_duration_sec,
        "user_hint": user_hint,
    }
    res = chat_json(
        ai_config,
        system_prompt,
        json.dumps(payload, ensure_ascii=False),
        temperature=0.75 if regenerate else 0.45,
    )
    if res and isinstance(res.get("shots"), list):
        items: list[ShotPlanItem] = []
        for s in res["shots"][:8]:
            scale = str(s.get("shot_scale", "中景")).strip()
            if scale not in ("远景", "中景", "特写"):
                scale = "中景"
            desc = str(s.get("description", "")).strip()
            if desc:
                items.append(
                    ShotPlanItem(
                        plan_id=f"plan_{uuid.uuid4().hex[:6]}",
                        shot_scale=scale,
                        description=desc,
                        suggested_sec=round(max(1.5, min(max_per_shot, float(s.get("suggested_sec", 3.5)))), 1),
                    )
                )
        if items:
            return items, True

    key = "美食探店" if "探店" in theme else ("旅行记录" if "旅行" in theme else "日常生活")
    template = _DEFAULT_PLANS.get(theme, _DEFAULT_PLANS[key])
    scale_ratio = max(1.0, target_duration_sec / 18.0)
    fallback = [
        ShotPlanItem(
            plan_id=f"plan_{i:02d}",
            shot_scale=sc,
            description=desc,
            suggested_sec=round(min(max_per_shot, sec * scale_ratio), 1),
        )
        for i, (sc, desc, sec) in enumerate(template, start=1)
    ]
    return fallback, False


def generate_shot_checklist(
    theme: str,
    title: str,
    target_duration_sec: float = 20.0,
    user_hint: str = "",
    ai_config: AIConfig | None = None,
) -> list[ShotPlanItem]:
    items, _ = generate_shot_checklist_with_source(
        theme=theme,
        title=title,
        target_duration_sec=target_duration_sec,
        user_hint=user_hint,
        ai_config=ai_config,
    )
    return items


def detect_missing_shots(
    assets: list[MediaAsset],
    shot_plan: list[ShotPlanItem] | None = None,
) -> dict[str, list[str]]:
    """分析当前可用素材的景别分布，返回缺失提示列表与已覆盖景别。"""
    active_assets = [a for a in assets if not a.excluded]
    if not active_assets:
        return {"suggestions": ["尚未导入可用视频素材，请先上传 2～5 段手机实拍视频。"], "covered_scales": []}

    valid = [a for a in active_assets if not a.is_shaky_or_blurry]
    covered = sorted({a.shot_scale for a in valid})
    tips: list[str] = []

    if len(valid) < 2:
        tips.append("清晰可用素材不足 2 段，建议稳持手机补拍 1～2 段核心画面。")
    if "远景" not in covered:
        tips.append("当前缺少「远景」环境交代镜头（如店铺门头、街道或全景），建议补拍一段 3 秒平稳远景。")
    if "特写" not in covered:
        tips.append("当前缺少「特写」细节镜头（如食物、饮品或局部细节），补拍特写能明显增强代入感。")
    if "中景" not in covered:
        tips.append("当前缺少「中景」主体活动镜头，建议补拍一段人物或场景主体中景。")

    low_q = sum(1 for a in active_assets if a.is_shaky_or_blurry)
    if low_q > 0:
        tips.append(f"有 {low_q} 段素材画质偏低（模糊或明显抖动），可在素材管理页查看并决定是否排除。")

    if shot_plan:
        todo = [p for p in shot_plan if not p.completed]
        if todo and len(valid) < len(shot_plan):
            tips.append(f"拍摄清单尚有 {len(todo)} 项未完成，可关注：{todo[0].description}")

    if not tips:
        tips.append("素材景别（远景/中景/特写）与画质覆盖均衡，可直接进入口述录入与智能粗剪！")
    return {"suggestions": tips, "covered_scales": covered}
