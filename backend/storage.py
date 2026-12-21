from __future__ import annotations

import json
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from core.ai_client import AIConfig
from core.edl_manager import EDLVersionManager
from core.memory_manager import (
    ProjectMemory,
    UserPreferences,
    load_project_memory,
    load_user_preferences,
    save_project_memory,
    save_user_preferences,
)
from core.metrics_tracker import PipelineMetricsTracker
from core.models import EDLProject, MediaAsset
from core.multimodal_index import load_or_build_multimodal_index, save_multimodal_index

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
PROJECTS_DIR = DATA_DIR / "projects"
PROJECTS_DIR.mkdir(parents=True, exist_ok=True)

AI_SETTINGS_PATH = DATA_DIR / "ai_settings.json"


def load_ai_config() -> AIConfig:
    if AI_SETTINGS_PATH.exists():
        try:
            d = json.loads(AI_SETTINGS_PATH.read_text(encoding="utf-8"))
            return AIConfig(
                api_key=str(d.get("api_key", "")),
                base_url=str(d.get("base_url", "https://api.siliconflow.cn/v1")),
                chat_model=str(d.get("chat_model", "Qwen/Qwen2.5-72B-Instruct")),
                vlm_model=str(d.get("vlm_model", "Qwen/Qwen2.5-VL-72B-Instruct")),
                asr_model=str(d.get("asr_model", "FunAudioLLM/SenseVoiceSmall")),
            )
        except Exception:
            pass
    return AIConfig.from_env()


def save_ai_config(cfg: AIConfig) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    AI_SETTINGS_PATH.write_text(
        json.dumps(
            {
                "api_key": cfg.api_key,
                "base_url": cfg.base_url,
                "chat_model": cfg.chat_model,
                "vlm_model": cfg.vlm_model,
                "asr_model": cfg.asr_model,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def load_global_preferences() -> UserPreferences:
    return load_user_preferences(DATA_DIR)


def save_global_preferences(prefs: UserPreferences) -> UserPreferences:
    return save_user_preferences(DATA_DIR, prefs)


def project_dir(pid: str) -> Path:
    return PROJECTS_DIR / pid


def ensure_project_exists(pid: str) -> Path:
    pdir = project_dir(pid)
    if not (pdir / "state.json").exists():
        raise FileNotFoundError(f"项目 {pid} 不存在")
    return pdir


def path_to_media_url(pid: str, file_path: Any) -> str:
    """将项目目录下的本地绝对路径转换为前端可直接预览的 /api/v1/media/{pid}/... URL。"""
    if not file_path:
        return ""
    p = Path(file_path).resolve()
    pdir = project_dir(pid).resolve()
    try:
        rel = p.relative_to(pdir).as_posix()
        return f"/api/v1/media/{pid}/{rel}"
    except ValueError:
        return ""


def serialize_asset_for_client(pid: str, asset: MediaAsset) -> dict[str, Any]:
    from dataclasses import asdict

    d = asdict(asset)
    d["video_url"] = path_to_media_url(pid, asset.file_path)
    d["thumb_url"] = path_to_media_url(pid, asset.keyframes[0].image_path) if asset.keyframes else ""
    for kf, kf_d in zip(asset.keyframes, d["keyframes"]):
        kf_d["image_url"] = path_to_media_url(pid, kf.image_path)
    return d


def serialize_project_for_client(project: EDLProject, extra_meta: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    pid = project.project_id
    d = project.to_dict()
    asset_url_map: dict[str, dict[str, str]] = {}
    serialized_assets = []
    for a in project.assets:
        sa = serialize_asset_for_client(pid, a)
        serialized_assets.append(sa)
        asset_url_map[a.asset_id] = {"video_url": sa["video_url"], "thumb_url": sa["thumb_url"], "name": a.filename}
    d["assets"] = serialized_assets

    for c_dict in d.get("timeline", []):
        ainfo = asset_url_map.get(c_dict.get("asset_id", ""), {})
        c_dict["video_url"] = ainfo.get("video_url", "")
        c_dict["thumb_url"] = ainfo.get("thumb_url", "")
        c_dict["asset_name"] = ainfo.get("name", c_dict.get("asset_id", ""))

    for p_dict in d.get("pip_clips", []):
        ainfo = asset_url_map.get(p_dict.get("asset_id", ""), {})
        p_dict["video_url"] = ainfo.get("video_url", "")
        p_dict["thumb_url"] = ainfo.get("thumb_url", "")
        if not p_dict.get("label"):
            p_dict["label"] = ainfo.get("name", p_dict.get("asset_id", ""))

    if extra_meta:
        d["updated_at"] = extra_meta.get("updated_at", "")
        d["narration_inputs"] = extra_meta.get("narration_inputs", [])
        d["uploaded_audio_url"] = path_to_media_url(pid, extra_meta.get("uploaded_audio_path", ""))
        d["bgm_url"] = path_to_media_url(pid, extra_meta.get("bgm_path", ""))
        renders = extra_meta.get("renders", {})
        d["renders"] = {
            str(ver): {**info, "video_url": path_to_media_url(pid, info.get("output_path", ""))}
            for ver, info in renders.items()
        }
        cur_render = d["renders"].get(str(project.version))
        d["latest_render_url"] = cur_render["video_url"] if cur_render else ""
    return d


class ProjectStore:
    """管理单个项目在磁盘上的唯一事实状态、多模态索引、项目记忆、多版本快照与评测数据。"""

    def __init__(self, pid: str) -> None:
        self.pid = pid
        self.dir = project_dir(pid)
        self.state_file = self.dir / "state.json"
        self.versions_dir = self.dir / "edl_versions"
        self.metrics_file = self.dir / "metrics.json"

    @classmethod
    def create_new(cls, title: str, theme: str, aspect_ratio: str, target_duration_sec: float) -> "ProjectStore":
        pid = f"proj_{uuid.uuid4().hex[:8]}"
        store = cls(pid)
        for sub in ("uploads", "keyframes", "audio", "clip_cache", "renders", "edl_versions"):
            (store.dir / sub).mkdir(parents=True, exist_ok=True)

        prefs = load_global_preferences()
        proj = EDLProject(
            project_id=pid,
            title=title,
            theme=theme,
            aspect_ratio=aspect_ratio or prefs.default_aspect_ratio,
            target_duration_sec=target_duration_sec,
            version=1,
            state_revision=1,
            ai_perception_state="synced",
            status="draft",
            subtitle_mode=prefs.default_subtitle_mode,
            keep_original_audio=prefs.default_keep_original_audio,
            bgm_ducking=prefs.default_bgm_ducking,
        )
        meta = {
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "current_version": 1,
            "narration_inputs": [],
            "uploaded_audio_path": "",
            "bgm_path": "",
            "renders": {},
        }
        store.save_project(proj, meta=meta, save_version_snapshot=False)
        PipelineMetricsTracker().save(store.metrics_file)
        mem = ProjectMemory()
        mem.append_message(
            "assistant",
            f"已创建项目「{title}」。你可以先在左侧导入视频素材，然后直接在这里用自然语言告诉我你想怎么剪，或者在下方多轨时间轴手动精修。",
            intent="welcome",
            mode="qa",
            state_revision=1,
        )
        store.save_memory(mem)
        return store

    def load_project_and_meta(self) -> tuple[EDLProject, dict[str, Any]]:
        if not self.state_file.exists():
            raise FileNotFoundError(f"项目 {self.pid} 不存在")
        raw = json.loads(self.state_file.read_text(encoding="utf-8"))
        proj = EDLProject.from_dict(raw["project"])
        meta = dict(raw.get("meta", {}))
        return proj, meta

    def save_project(
        self,
        project: EDLProject,
        meta: Optional[dict[str, Any]] = None,
        save_version_snapshot: bool = True,
        refresh_index: bool = True,
    ) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self.versions_dir.mkdir(parents=True, exist_ok=True)
        if meta is None:
            _, meta = self.load_project_and_meta()
        meta["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        meta["current_version"] = project.version

        self.state_file.write_text(
            json.dumps({"project": project.to_dict(), "meta": meta}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        if save_version_snapshot and project.timeline:
            project.save(self.versions_dir / f"v{project.version}.json")
        if refresh_index:
            save_multimodal_index(self.dir, project)

    def load_multimodal_index(self, project: Optional[EDLProject] = None) -> dict[str, Any]:
        proj = project if project is not None else self.load_project_and_meta()[0]
        return load_or_build_multimodal_index(self.dir, proj)

    def load_memory(self) -> ProjectMemory:
        return load_project_memory(self.dir)

    def save_memory(self, mem: ProjectMemory) -> ProjectMemory:
        return save_project_memory(self.dir, mem)

    def load_version_manager(self) -> EDLVersionManager:
        proj, _ = self.load_project_and_meta()
        snaps: dict[int, EDLProject] = {}
        if self.versions_dir.exists():
            for vf in sorted(self.versions_dir.glob("v*.json")):
                p = EDLProject.load(vf)
                snaps[p.version] = p
        if not snaps:
            mgr = EDLVersionManager(proj)
            if proj.timeline:
                proj.save(self.versions_dir / f"v{proj.version}.json")
            return mgr

        first_v = min(snaps.keys())
        mgr = EDLVersionManager(snaps[first_v])
        for v, p in snaps.items():
            mgr._snapshots[v] = p
        if proj.version not in mgr._snapshots:
            mgr._snapshots[proj.version] = proj
        else:
            # 保持当前版本快照同步最新的素材库与非时间线属性（如新导入素材/手绘卡、state_revision、ui_state）
            mgr._snapshots[proj.version].assets = proj.assets
            mgr._snapshots[proj.version].state_revision = proj.state_revision
            mgr._snapshots[proj.version].ui_state = proj.ui_state
        mgr._current_version = proj.version
        return mgr

    def load_metrics(self) -> PipelineMetricsTracker:
        if self.metrics_file.exists():
            return PipelineMetricsTracker.from_dict(json.loads(self.metrics_file.read_text(encoding="utf-8")))
        return PipelineMetricsTracker()

    def save_metrics(self, tracker: PipelineMetricsTracker) -> None:
        tracker.save(self.metrics_file)


def list_all_projects(status_filter: str = "") -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if not PROJECTS_DIR.exists():
        return items
    for pdir in PROJECTS_DIR.iterdir():
        if not pdir.is_dir() or not (pdir / "state.json").exists():
            continue
        try:
            store = ProjectStore(pdir.name)
            proj, meta = store.load_project_and_meta()
            if status_filter and proj.status != status_filter:
                continue
            cover = ""
            if proj.assets and proj.assets[0].keyframes:
                cover = path_to_media_url(proj.project_id, proj.assets[0].keyframes[0].image_path)
            renders = meta.get("renders", {})
            cur_r = renders.get(str(proj.version))
            items.append(
                {
                    "project_id": proj.project_id,
                    "title": proj.title,
                    "theme": proj.theme,
                    "status": proj.status,
                    "aspect_ratio": proj.aspect_ratio,
                    "target_duration_sec": proj.target_duration_sec,
                    "total_duration_sec": proj.total_duration_sec,
                    "version": proj.version,
                    "state_revision": proj.state_revision,
                    "ai_perception_state": proj.ai_perception_state,
                    "assets_count": len(proj.assets),
                    "clips_count": len(proj.timeline),
                    "pip_count": len(proj.pip_clips),
                    "updated_at": meta.get("updated_at", ""),
                    "cover_url": cover,
                    "latest_render_url": path_to_media_url(proj.project_id, cur_r["output_path"]) if cur_r else "",
                }
            )
        except Exception:
            continue

    items.sort(key=lambda x: x.get("updated_at", ""), reverse=True)
    return items


def delete_project_dir(pid: str) -> float:
    pdir = ensure_project_exists(pid)
    total_bytes = sum(f.stat().st_size for f in pdir.rglob("*") if f.is_file())
    shutil.rmtree(pdir, ignore_errors=True)
    return round(total_bytes / (1024 * 1024), 2)
