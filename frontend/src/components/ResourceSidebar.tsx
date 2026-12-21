import React, { useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { EDLProject, EditAction, MediaAsset } from "../types/edl";
import { CreativePackPanel, type PackSubTab } from "./CreativePackPanel";

export type ResourceTab =
  | "assets"
  | "audio"
  | "subtitles"
  | "plan"
  | "doodle"
  | "style"
  | "shot"
  | "motion"
  | "beat"
  | "audit";

const DRAWER_TITLES: Record<ResourceTab, string> = {
  assets: "🎞️ 实拍素材库",
  audio: "🎵 音频与 BGM",
  subtitles: "📝 字幕与事实核对卡",
  plan: "📋 AI 拍摄策划",
  doodle: "🖍️ 手绘趣味片头",
  style: "🎨 电影画面风格",
  shot: "🎥 镜头语言配方",
  motion: "✨ 动态花字特效",
  beat: "🥁 音乐节奏卡点",
  audit: "🛡️ 成片连贯体检",
};

interface Props {
  project: EDLProject;
  activeTab: ResourceTab;
  collapsed?: boolean;
  onCloseDrawer?: () => void;
  selectedType: string;
  selectedId: string;
  playheadSec: number;
  onSelectEntity: (
    type: "asset" | "clip" | "pip" | "subtitle" | "",
    id: string,
    manualOpNote?: string
  ) => void;
  onSeek: (sec: number) => void;
  onProjectUpdate: (proj: EDLProject) => void;
  onApplyActions: (actions: EditAction[], instruction: string) => Promise<void>;
  notify: (msg: string) => void;
}

function makeAction(
  action_type: string,
  description: string,
  params: Record<string, unknown>
): EditAction {
  return {
    action_id: `act_${Math.random().toString(36).slice(2, 8)}`,
    action_type,
    description,
    params,
    enabled: true,
  };
}

export const ResourceSidebar: React.FC<Props> = ({
  project,
  activeTab,
  collapsed = false,
  onCloseDrawer,
  selectedType,
  selectedId,
  playheadSec,
  onSelectEntity,
  onSeek,
  onProjectUpdate,
  onApplyActions,
  notify,
}) => {
  const videoInputRef = useRef<HTMLInputElement | null>(null);
  const bgmInputRef = useRef<HTMLInputElement | null>(null);
  const voiceInputRef = useRef<HTMLInputElement | null>(null);

  const [uploading, setUploading] = useState(false);
  const [analyzing, setAnalyzing] = useState(false);
  const [renamingId, setRenamingId] = useState<string>("");
  const [renameDraft, setRenameDraft] = useState<string>("");

  // 字幕与事实核对局部输入状态（零延迟本地受控）
  const [factDrafts, setFactDrafts] = useState<Record<string, string>>({});
  const [subDrafts, setSubDrafts] = useState<Record<string, string>>({});
  const [narrationText, setNarrationText] = useState<string>("");
  const [parsingNarration, setParsingNarration] = useState(false);
  const [transcribingAsr, setTranscribingAsr] = useState(false);
  const [newIndSubText, setNewIndSubText] = useState("");
  const [newIndSubPos, setNewIndSubPos] = useState<"bottom" | "top" | "center">("top");

  // 策划与缺口检测状态
  const [planHint, setPlanHint] = useState<string>("");
  const [planning, setPlanning] = useState(false);
  const [gapSuggestions, setGapSuggestions] = useState<string[]>([]);
  const [coveredScales, setCoveredScales] = useState<string[]>([]);

  useEffect(() => {
    const fMap: Record<string, string> = {};
    (project.fact_checks || []).forEach((f) => {
      fMap[f.fact_id] = f.final_value || f.extracted_value || "";
    });
    setFactDrafts(fMap);

    const sMap: Record<string, string> = {};
    (project.timeline || []).forEach((c) => {
      sMap[c.clip_id] = c.subtitle_text || "";
    });
    setSubDrafts(sMap);
  }, [project.project_id, project.state_revision]);

  const unconfirmedFactsCount = (project.fact_checks || []).filter((f) => !f.confirmed).length;

  const refreshProject = async () => {
    const latest = await api.getProject(project.project_id);
    onProjectUpdate(latest);
  };

  const handleUploadVideos = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files || []);
    e.target.value = "";
    if (!files.length) return;
    setUploading(true);
    try {
      const res = await api.uploadFiles(project.project_id, files, "video", true);
      await refreshProject();
      const okCount = res.uploaded?.length || 0;
      const failCount = res.failed?.length || 0;
      notify(
        failCount > 0
          ? `成功导入 ${okCount} 段素材（${failCount} 段异常已跳过），后台正在自动建立 L2 多模态索引`
          : `成功导入 ${okCount} 段素材，后台已启动 L1→L2 多模态索引`
      );
    } catch (err) {
      notify(`导入失败：${(err as Error).message}`);
    } finally {
      setUploading(false);
    }
  };

  const handleDeepAnalyze = async () => {
    if (!project.assets.length) {
      notify("请先导入视频素材");
      return;
    }
    setAnalyzing(true);
    try {
      const res = await api.analyzeAssets(project.project_id, true);
      await refreshProject();
      notify(`三维画质体检与 VLM 索引完成（耗时 ${res.elapsed_sec}s）`);
    } catch (err) {
      notify(`分析失败：${(err as Error).message}`);
    } finally {
      setAnalyzing(false);
    }
  };

  const startRename = (asset: MediaAsset, e: React.MouseEvent) => {
    e.stopPropagation();
    setRenamingId(asset.asset_id);
    setRenameDraft(asset.filename);
  };

  const commitRename = async (asset: MediaAsset) => {
    const trimmed = renameDraft.trim();
    setRenamingId("");
    if (!trimmed || trimmed === asset.filename) return;
    try {
      await api.patchAsset(project.project_id, asset.asset_id, { filename: trimmed });
      await refreshProject();
      notify(`素材已重命名为「${trimmed}」`);
    } catch (err) {
      notify(`重命名失败：${(err as Error).message}`);
    }
  };

  const toggleExcludeAsset = async (asset: MediaAsset, e: React.MouseEvent) => {
    e.stopPropagation();
    try {
      await api.patchAsset(project.project_id, asset.asset_id, { excluded: !asset.excluded });
      await refreshProject();
      notify(!asset.excluded ? `已标记排除「${asset.filename}」（原文件安全保留）` : `已恢复「${asset.filename}」参与剪辑`);
    } catch (err) {
      notify(`更新素材状态失败：${(err as Error).message}`);
    }
  };

  const handleAddAssetToMain = async (asset: MediaAsset, e: React.MouseEvent) => {
    e.stopPropagation();
    const outSec = Number(Math.min(asset.duration_sec, 3.2).toFixed(2));
    await onApplyActions(
      [
        makeAction("add_clip", `将素材「${asset.filename}」追加至主轨`, {
          asset_id: asset.asset_id,
          in_sec: 0,
          out_sec: outSec,
          insert_index: -1,
        }),
      ],
      `手动添加素材 ${asset.filename} 到主轨`
    );
  };

  const handleAddAssetToPip = async (asset: MediaAsset, e: React.MouseEvent) => {
    e.stopPropagation();
    if (!project.timeline.length) {
      notify("请先向视频主轨添加至少一段镜头，或让右侧 AI 导演先生成初剪，再叠加画中画");
      return;
    }
    const startAt = Number(Math.min(Math.max(0, playheadSec), Math.max(0, project.total_duration_sec - 0.6)).toFixed(2));
    await onApplyActions(
      [
        makeAction("add_pip", `在 ${startAt}s 处叠加画中画「${asset.filename}」`, {
          asset_id: asset.asset_id,
          timeline_start_sec: startAt,
          duration_sec: Math.min(2.8, asset.duration_sec),
          scale: 0.34,
        }),
      ],
      `手动添加画中画 ${asset.filename}`
    );
  };

  const handleUploadBgm = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files || []);
    e.target.value = "";
    if (!files.length) return;
    setUploading(true);
    try {
      await api.uploadFiles(project.project_id, [files[0]], "bgm", false);
      await refreshProject();
      notify(`已配置背景音乐：${files[0].name}`);
    } catch (err) {
      notify(`BGM 上传失败：${(err as Error).message}`);
    } finally {
      setUploading(false);
    }
  };

  const handleUploadVoiceAndTranscribe = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files || []);
    e.target.value = "";
    if (!files.length) return;
    setUploading(true);
    try {
      await api.uploadFiles(project.project_id, [files[0]], "audio", false);
      const tr = await api.transcribeNarration(project.project_id, true);
      const joined = tr.transcripts.map((t) => t.text).filter(Boolean).join("。");
      if (joined) {
        setNarrationText(joined);
        await api.parseNarration(project.project_id, [{ text: joined, source_asset_id: "uploaded_audio" }]);
      }
      await refreshProject();
      notify(joined ? "配音转写与语义提取完成，可在字幕栏核对事实" : "配音已上传");
    } catch (err) {
      notify(`配音处理失败：${(err as Error).message}`);
    } finally {
      setUploading(false);
    }
  };

  const handleParseNarration = async () => {
    if (!narrationText.trim()) return;
    setParsingNarration(true);
    try {
      const res = await api.parseNarration(project.project_id, [
        { text: narrationText.trim(), source_asset_id: "manual" },
      ]);
      await refreshProject();
      notify(`已提取 ${res.segments.length} 个叙事单元、${res.fact_checks.length} 项待核对事实`);
    } catch (err) {
      notify(`解析失败：${(err as Error).message}`);
    } finally {
      setParsingNarration(false);
    }
  };

  const handleConfirmFact = async (factId: string) => {
    const val = (factDrafts[factId] || "").trim();
    if (!val) return;
    try {
      const res = await api.confirmFact(project.project_id, factId, val);
      onProjectUpdate(res.edl);
      notify(`已核实事实「${val}」，关联字幕已同步更新`);
    } catch (err) {
      notify(`事实核对失败：${(err as Error).message}`);
    }
  };

  const handleSaveClipSubtitle = async (clipId: string) => {
    const txt = subDrafts[clipId] ?? "";
    await onApplyActions(
      [
        makeAction("update_subtitle", `更新镜头 ${clipId} 字幕`, {
          clip_id: clipId,
          subtitle_text: txt,
        }),
      ],
      `手动修改 ${clipId} 字幕`
    );
  };

  const handleUpdateSubtitleStyle = async (patch: Record<string, unknown>, desc: string) => {
    await onApplyActions(
      [makeAction("update_project_settings", desc, { subtitle_style: patch })],
      desc
    );
  };

  const handleAutoAsrToSubtitles = async () => {
    if (!project.assets.length) {
      notify("请先导入包含原声的视频素材");
      return;
    }
    setTranscribingAsr(true);
    try {
      const tr = await api.transcribeNarration(project.project_id, false);
      const validItems = (tr.transcripts || []).filter((t) => t.ok && t.text.trim());
      if (!validItems.length) {
        notify("未在当前视频原声中检测到清晰人声，您也可手动输入字幕或上传配音");
        return;
      }
      await api.parseNarration(
        project.project_id,
        validItems.map((t) => ({ text: t.text.trim(), source_asset_id: t.source_asset_id }))
      );
      const byAsset: Record<string, string> = {};
      validItems.forEach((t) => {
        byAsset[t.source_asset_id] = t.text.trim();
      });
      const subActions: EditAction[] = [];
      project.timeline.forEach((c) => {
        const matched = byAsset[c.asset_id];
        if (matched && !c.locked) {
          subActions.push(
            makeAction("update_subtitle", `自动填充 ${c.clip_id} 原声字幕`, {
              clip_id: c.clip_id,
              subtitle_text: matched.slice(0, 42),
            })
          );
        }
      });
      if (subActions.length) {
        await onApplyActions(subActions, "一键识别原声自动铺设字幕");
      } else {
        await refreshProject();
      }
      notify(`原声识别完成（识别到 ${validItems.length} 段口述），已同步事实核对卡与字幕轨`);
    } catch (err) {
      notify(`原声转字幕失败：${(err as Error).message}`);
    } finally {
      setTranscribingAsr(false);
    }
  };

  const handleRegeneratePlan = async () => {
    setPlanning(true);
    try {
      const res = await api.generateShotPlan(project.project_id, {
        user_hint: planHint.trim() || undefined,
      });
      onProjectUpdate(res.project);
      notify(res.used_llm ? "已通过大模型重新生成专属拍摄清单" : "已按场景模板生成拍摄清单");
    } catch (err) {
      notify(`策划生成失败：${(err as Error).message}`);
    } finally {
      setPlanning(false);
    }
  };

  const handleTogglePlanItem = async (planId: string, completed: boolean) => {
    try {
      const res = await api.toggleShotPlan(project.project_id, planId, completed);
      onProjectUpdate({ ...project, shot_plan: res.shot_plan });
    } catch (err) {
      notify(`状态更新失败：${(err as Error).message}`);
    }
  };

  const handleCheckGaps = async () => {
    try {
      const res = await api.getShotGaps(project.project_id);
      setGapSuggestions(res.suggestions || []);
      setCoveredScales(res.covered_scales || []);
      notify("已完成现有素材与策划清单缺口比对");
    } catch (err) {
      notify(`缺口检测失败：${(err as Error).message}`);
    }
  };

  const selectedAsset =
    selectedType === "asset" ? project.assets.find((a) => a.asset_id === selectedId) : undefined;

  const isCreativeTab = (
    ["doodle", "style", "shot", "motion", "beat", "audit"] as ResourceTab[]
  ).includes(activeTab);

  return (
    <aside className={`res-sidebar ${collapsed ? "collapsed" : ""}`}>
      <div className="drawer-header">
        <span>{DRAWER_TITLES[activeTab]}</span>
        {onCloseDrawer && (
          <button
            className="icon-toggle-btn"
            title="收起子功能抽屉（监视器与时间轴自动铺满）"
            onClick={onCloseDrawer}
          >
            ✕
          </button>
        )}
      </div>

      <div className="res-body">
        {/* ==================== Tab 1: 素材库 ==================== */}
        {activeTab === "assets" && (
          <>
            <input
              ref={videoInputRef}
              type="file"
              accept="video/*"
              multiple
              style={{ display: "none" }}
              onChange={handleUploadVideos}
            />
            <div style={{ display: "flex", gap: 6 }}>
              <button
                className="btn btn-primary btn-sm"
                style={{ flex: 1 }}
                disabled={uploading}
                onClick={() => videoInputRef.current?.click()}
              >
                {uploading ? "导入中..." : "＋ 导入视频"}
              </button>
              <button
                className="btn btn-sm"
                disabled={analyzing || project.assets.length === 0}
                onClick={handleDeepAnalyze}
                title="执行 OpenCV 三维画质体检与代表帧 VLM 标签提取"
              >
                {analyzing ? "分析中..." : "🔍 画质/VLM"}
              </button>
            </div>

            {project.assets.length === 0 ? (
              <div className="card" style={{ textAlign: "center", padding: "28px 12px", color: "var(--text-sub)", fontSize: 12 }}>
                点击上方「＋ 导入视频」批量添加手机或相机实拍素材。<br />
                导入后自动分层建立 L1/L2 多模态索引。
              </div>
            ) : (
              <div className="media-grid">
                {project.assets.map((a) => {
                  const isSel = selectedType === "asset" && selectedId === a.asset_id;
                  const scorePct = Math.round((a.quality_score || 0) * 100);
                  return (
                    <div
                      key={a.asset_id}
                      className={`media-card ${isSel ? "selected" : ""}`}
                      style={{ opacity: a.excluded ? 0.46 : 1 }}
                      onClick={() => onSelectEntity("asset", a.asset_id, `在素材库选中了 ${a.filename}`)}
                    >
                      <div className="media-thumb">
                        {a.thumb_url ? (
                          <img src={a.thumb_url} alt={a.filename} />
                        ) : (
                          <div style={{ padding: 16, fontSize: 11, color: "#94A3B8" }}>🎬 {a.duration_sec}s</div>
                        )}

                        {/* 左上角：分层索引等级 + 景别 */}
                        <span
                          style={{
                            position: "absolute",
                            top: 4,
                            left: 4,
                            background: "rgba(15,23,42,0.78)",
                            color: "#38BDF8",
                            fontSize: 10,
                            padding: "1px 5px",
                            borderRadius: 4,
                            fontWeight: 700,
                          }}
                        >
                          {a.index_level || (a.analyzed ? "L2" : "L1")}
                          {a.shot_scale ? `·${a.shot_scale}` : ""}
                        </span>

                        {/* 右上角：三维画质评分 */}
                        <span
                          style={{
                            position: "absolute",
                            top: 4,
                            right: 4,
                            background: a.is_shaky_or_blurry ? "rgba(239,68,68,0.88)" : "rgba(22,163,74,0.85)",
                            color: "#FFF",
                            fontSize: 10,
                            padding: "1px 5px",
                            borderRadius: 4,
                            fontWeight: 600,
                          }}
                        >
                          {a.is_shaky_or_blurry ? "⚠ 低质" : `${scorePct}分`}
                        </span>

                        {/* 右下角：时长 */}
                        <span
                          style={{
                            position: "absolute",
                            bottom: 4,
                            right: 4,
                            background: "rgba(0,0,0,0.72)",
                            color: "#FFF",
                            fontSize: 10,
                            padding: "1px 5px",
                            borderRadius: 4,
                          }}
                        >
                          {a.duration_sec.toFixed(1)}s
                        </span>

                        {/* 悬浮快捷上轨按钮 */}
                        <div className="media-hover-overlay">
                          <div style={{ display: "flex", gap: 4 }}>
                            <button
                              className="btn btn-primary btn-sm"
                              style={{ padding: "2px 7px", fontSize: 11 }}
                              onClick={(e) => handleAddAssetToMain(a, e)}
                            >
                              ＋主轨
                            </button>
                            <button
                              className="btn btn-sm"
                              style={{ padding: "2px 7px", fontSize: 11, background: "#7C3AED", color: "#FFF", borderColor: "#8B5CF6" }}
                              onClick={(e) => handleAddAssetToPip(a, e)}
                            >
                              🖼️画中画
                            </button>
                          </div>
                          <button
                            className="btn btn-sm"
                            style={{ padding: "1px 6px", fontSize: 10 }}
                            onClick={(e) => toggleExcludeAsset(a, e)}
                          >
                            {a.excluded ? "恢复采用" : "建议排除"}
                          </button>
                        </div>
                      </div>

                      <div style={{ padding: "6px 7px" }}>
                        {renamingId === a.asset_id ? (
                          <input
                            className="input"
                            style={{ padding: "2px 5px", fontSize: 11.5 }}
                            autoFocus
                            value={renameDraft}
                            onClick={(e) => e.stopPropagation()}
                            onChange={(e) => setRenameDraft(e.target.value)}
                            onBlur={() => commitRename(a)}
                            onKeyDown={(e) => {
                              if (e.key === "Enter") commitRename(a);
                              if (e.key === "Escape") setRenamingId("");
                            }}
                          />
                        ) : (
                          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 4 }}>
                            <span
                              style={{
                                fontSize: 11.5,
                                fontWeight: 600,
                                overflow: "hidden",
                                textOverflow: "ellipsis",
                                whiteSpace: "nowrap",
                              }}
                              title="双击或点右侧图标可自定义重命名"
                              onDoubleClick={(e) => startRename(a, e)}
                            >
                              {a.filename}
                            </span>
                            <button
                              className="btn-ghost"
                              style={{ border: "none", color: "var(--text-muted)", cursor: "pointer", padding: "0 2px", fontSize: 11 }}
                              title="自定义命名素材"
                              onClick={(e) => startRename(a, e)}
                            >
                              ✎
                            </button>
                          </div>
                        )}
                        <div
                          style={{
                            fontSize: 10.5,
                            color: "var(--text-sub)",
                            marginTop: 2,
                            overflow: "hidden",
                            textOverflow: "ellipsis",
                            whiteSpace: "nowrap",
                          }}
                        >
                          {a.scene_summary || `${a.width}×${a.height} · ${a.fps}fps`}
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}

            {/* 选中素材的三维画质体检与语义标签详情卡 */}
            {selectedAsset && (
              <div className="card" style={{ fontSize: 11.5, display: "grid", gap: 5 }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <strong>🔎 {selectedAsset.filename}</strong>
                  <span className="badge badge-info">
                    {selectedAsset.width}×{selectedAsset.height}
                  </span>
                </div>
                <div style={{ color: "var(--text-sub)" }}>
                  清晰 {Math.round(selectedAsset.sharpness_score * 100)} · 稳定{" "}
                  {Math.round(selectedAsset.stability_score * 100)} · 曝光{" "}
                  {Math.round(selectedAsset.exposure_score * 100)}
                  {selectedAsset.low_quality_reason ? `（⚠ ${selectedAsset.low_quality_reason}）` : ""}
                </div>
                {selectedAsset.scene_summary && (
                  <div style={{ color: "var(--text)" }}>画面：{selectedAsset.scene_summary}</div>
                )}
                {selectedAsset.visual_tags?.length > 0 && (
                  <div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
                    {selectedAsset.visual_tags.slice(0, 6).map((tag) => (
                      <span key={tag} className="badge badge-muted">
                        #{tag}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            )}
          </>
        )}

        {/* ==================== AI 创意包装 6 大能力直达抽屉 ==================== */}
        {isCreativeTab && (
          <CreativePackPanel
            project={project}
            controlledSubTab={activeTab as PackSubTab}
            onProjectUpdate={onProjectUpdate}
            onApplyActions={onApplyActions}
            notify={notify}
          />
        )}

        {/* ==================== Tab 2: 音频与配音 ==================== */}
        {activeTab === "audio" && (
          <div style={{ display: "grid", gap: 10 }}>
            <input
              ref={bgmInputRef}
              type="file"
              accept="audio/*"
              style={{ display: "none" }}
              onChange={handleUploadBgm}
            />
            <input
              ref={voiceInputRef}
              type="file"
              accept="audio/*"
              style={{ display: "none" }}
              onChange={handleUploadVoiceAndTranscribe}
            />

            <div className="card" style={{ display: "grid", gap: 8 }}>
              <div style={{ fontWeight: 600, fontSize: 12.5 }}>🎵 背景音乐（BGM）</div>
              <div style={{ fontSize: 11.5, color: "var(--text-sub)" }}>
                {project.bgm_url ? "✅ 已加载自定义 BGM 音轨" : "默认渲染内置轻音乐（可上传自定义 MP3/WAV）"}
              </div>
              <button className="btn btn-sm" disabled={uploading} onClick={() => bgmInputRef.current?.click()}>
                {uploading ? "上传中..." : "上传自定义 BGM"}
              </button>
            </div>

            <div className="card" style={{ display: "grid", gap: 8 }}>
              <div style={{ fontWeight: 600, fontSize: 12.5 }}>🎙️ 口述配音与原声混音控制</div>
              <label style={{ display: "flex", alignItems: "center", justifyContent: "space-between", fontSize: 12 }}>
                <span>保留实拍视频原声</span>
                <input
                  type="checkbox"
                  checked={project.keep_original_audio ?? true}
                  onChange={(e) =>
                    onApplyActions(
                      [
                        makeAction("update_project_settings", "切换保留视频原声设置", {
                          keep_original_audio: e.target.checked,
                        }),
                      ],
                      "切换保留视频原声"
                    )
                  }
                />
              </label>

              <label style={{ display: "flex", alignItems: "center", justifyContent: "space-between", fontSize: 12 }}>
                <span>人声自动闪避（BGM Ducking）</span>
                <input
                  type="checkbox"
                  checked={project.bgm_ducking ?? true}
                  onChange={(e) =>
                    onApplyActions(
                      [
                        makeAction("update_project_settings", "切换 BGM 自动闪避人声", {
                          bgm_ducking: e.target.checked,
                        }),
                      ],
                      "切换 BGM 自动闪避"
                    )
                  }
                />
              </label>

              <button className="btn btn-sm" disabled={uploading} onClick={() => voiceInputRef.current?.click()}>
                🎙️ 上传口述录音并自动 ASR 转写
              </button>
            </div>
          </div>
        )}

        {/* ==================== Tab 3: 字幕样式、一键转字幕与事实核对卡 ==================== */}
        {activeTab === "subtitles" && (() => {
          const curSubStyle = project.subtitle_style || {
            preset: "clean_outline",
            font_size: "medium",
            position: "bottom",
            visible: true,
          };
          const SUB_STYLE_CARDS = [
            {
              id: "clean_outline",
              name: "极简白字描边",
              sampleStyle: {
                color: "#FFFFFF",
                textShadow: "-1px -1px 0 #0F172A, 1px -1px 0 #0F172A, -1px 1px 0 #0F172A, 1px 1px 0 #0F172A",
                background: "transparent",
              },
            },
            {
              id: "cinema_thin",
              name: "电影感细体",
              sampleStyle: {
                color: "#F8FAFC",
                letterSpacing: "2px",
                fontWeight: 500,
                textShadow: "0 2px 6px rgba(0,0,0,0.9)",
                background: "transparent",
              },
            },
            {
              id: "dark_pill",
              name: "柔和黑底胶囊",
              sampleStyle: {
                color: "#FFFFFF",
                background: "rgba(15, 23, 42, 0.82)",
                padding: "2px 8px",
                borderRadius: 6,
              },
            },
            {
              id: "warm_film",
              name: "经典暖黄胶片",
              sampleStyle: {
                color: "#FDE082",
                textShadow: "-1px -1px 0 #18120C, 1px 1px 0 #18120C",
                background: "transparent",
              },
            },
          ];
          return (
          <div style={{ display: "grid", gap: 10 }}>
            {/* 一键原声转字幕 + 全局显隐 */}
            <div style={{ display: "flex", gap: 6 }}>
              <button
                className="btn btn-primary btn-sm"
                style={{ flex: 1 }}
                disabled={transcribingAsr || project.assets.length === 0}
                onClick={handleAutoAsrToSubtitles}
              >
                {transcribingAsr ? "🎙️ 识别中..." : "🎙️ 原声一键转字幕"}
              </button>
              <button
                className="btn btn-sm"
                title="不删除文案，仅切换全片字幕显示/隐藏"
                onClick={() =>
                  handleUpdateSubtitleStyle(
                    { visible: !curSubStyle.visible },
                    curSubStyle.visible ? "隐藏全片字幕显示" : "恢复全片字幕显示"
                  )
                }
              >
                {curSubStyle.visible ? "👁️ 隐藏" : "👁️ 显示"}
              </button>
            </div>

            {/* 字幕样式可视化预览卡片（前端与导出 100% 所见即所得） */}
            <div className="card" style={{ display: "grid", gap: 7 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <strong style={{ fontSize: 12 }}>🎨 字幕视觉样式</strong>
                <span className={`badge ${curSubStyle.visible ? "badge-ok" : "badge-muted"}`}>
                  {curSubStyle.visible ? "显示中" : "已隐藏"}
                </span>
              </div>
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6 }}>
                {SUB_STYLE_CARDS.map((sc) => {
                  const active = curSubStyle.visible && curSubStyle.preset === sc.id;
                  return (
                    <div
                      key={sc.id}
                      onClick={() =>
                        handleUpdateSubtitleStyle(
                          { preset: sc.id, visible: true },
                          `切换字幕样式为「${sc.name}」`
                        )
                      }
                      style={{
                        borderRadius: 8,
                        overflow: "hidden",
                        cursor: "pointer",
                        border: active ? "2px solid var(--primary)" : "1px solid var(--border)",
                        background: "var(--bg-elev)",
                      }}
                    >
                      <div
                        style={{
                          height: 40,
                          background: "linear-gradient(135deg, #334155, #1E293B)",
                          display: "flex",
                          alignItems: "center",
                          justifyContent: "center",
                          fontSize: 11.5,
                          fontWeight: 600,
                        }}
                      >
                        <span style={sc.sampleStyle}>雪山日出</span>
                      </div>
                      <div style={{ padding: "4px 6px", fontSize: 11, textAlign: "center", fontWeight: active ? 700 : 500 }}>
                        {sc.name}
                      </div>
                    </div>
                  );
                })}
              </div>

              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6, fontSize: 11 }}>
                <div style={{ display: "flex", alignItems: "center", gap: 4 }}>
                  <span style={{ color: "var(--text-sub)" }}>字号</span>
                  {(
                    [
                      ["small", "小"],
                      ["medium", "中"],
                      ["large", "大"],
                    ] as const
                  ).map(([k, lbl]) => (
                    <button
                      key={k}
                      className={`btn btn-sm ${curSubStyle.font_size === k ? "btn-primary" : ""}`}
                      style={{ padding: "1px 7px", fontSize: 10.5 }}
                      onClick={() => handleUpdateSubtitleStyle({ font_size: k }, `字幕字号设为${lbl}`)}
                    >
                      {lbl}
                    </button>
                  ))}
                </div>
                <button
                  className={`btn btn-sm ${curSubStyle.position === "raised" ? "btn-primary" : ""}`}
                  style={{ padding: "1px 7px", fontSize: 10.5 }}
                  title="避让抖音/小红书底部文案区"
                  onClick={() =>
                    handleUpdateSubtitleStyle(
                      { position: curSubStyle.position === "raised" ? "bottom" : "raised" },
                      curSubStyle.position === "raised" ? "字幕位置设为标准靠下" : "字幕位置上移避让底部区"
                    )
                  }
                >
                  {curSubStyle.position === "raised" ? "⬆ 已避让底部" : "⬇ 标准靠下"}
                </button>
              </div>
            </div>

            {/* 独立跨镜多字幕轨快捷添加 */}
            <div className="card" style={{ display: "grid", gap: 6 }}>
              <strong style={{ fontSize: 12 }}>✨ 添加独立跨镜/叠加字幕</strong>
              <div style={{ display: "flex", gap: 5 }}>
                <input
                  className="input"
                  style={{ fontSize: 11.5, padding: "4px 7px" }}
                  placeholder="例如：Day 1 · 珠峰大本营（可与底部字幕同屏）"
                  value={newIndSubText}
                  onChange={(e) => setNewIndSubText(e.target.value)}
                />
                <select
                  className="select"
                  style={{ width: 68, padding: "4px 4px", fontSize: 11 }}
                  value={newIndSubPos}
                  onChange={(e) => setNewIndSubPos(e.target.value as "bottom" | "top" | "center")}
                >
                  <option value="top">顶部</option>
                  <option value="bottom">底部</option>
                  <option value="center">居中</option>
                </select>
              </div>
              <button
                className="btn btn-sm"
                disabled={!newIndSubText.trim()}
                onClick={async () => {
                  const st = Number(Math.max(0, playheadSec).toFixed(2));
                  const ed = Number(Math.min(Math.max(project.total_duration_sec, st + 3.0), st + 3.5).toFixed(2));
                  await onApplyActions(
                    [
                      makeAction("add_subtitle_item", `添加独立字幕「${newIndSubText.trim()}」`, {
                        text: newIndSubText.trim(),
                        start_sec: st,
                        end_sec: ed,
                        position: newIndSubPos,
                      }),
                    ],
                    `添加独立字幕`
                  );
                  setNewIndSubText("");
                }}
              >
                ＋ 在播放头 ({playheadSec.toFixed(1)}s) 叠加字幕层
              </button>

              {(project.subtitles || []).length > 0 && (
                <div style={{ display: "grid", gap: 4, marginTop: 2 }}>
                  {(project.subtitles || []).map((s) => (
                    <div
                      key={s.sub_id}
                      style={{
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "space-between",
                        gap: 6,
                        background: "var(--bg-input)",
                        padding: "4px 7px",
                        borderRadius: 6,
                        fontSize: 11,
                      }}
                    >
                      <span
                        style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", cursor: "pointer" }}
                        onClick={() => {
                          onSelectEntity("subtitle", s.sub_id);
                          onSeek(s.start_sec);
                        }}
                      >
                        轨{(s.track_index ?? 0) + 1} · {s.start_sec}s~{s.end_sec}s · {s.text}
                      </span>
                      <button
                        className="btn btn-sm btn-danger"
                        style={{ padding: "1px 6px", fontSize: 10 }}
                        onClick={() =>
                          onApplyActions(
                            [makeAction("remove_subtitle_item", `删除独立字幕 ${s.sub_id}`, { sub_id: s.sub_id })],
                            `删除独立字幕`
                          )
                        }
                      >
                        删
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* 事实核对卡内嵌置顶区 */}
            <div className="card" style={{ display: "grid", gap: 8, borderColor: unconfirmedFactsCount > 0 ? "var(--warn)" : undefined }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <strong style={{ fontSize: 12.5 }}>🛡️ 事实核对卡（防幻觉）</strong>
                <span className={`badge ${unconfirmedFactsCount > 0 ? "badge-warn" : "badge-ok"}`}>
                  {unconfirmedFactsCount > 0 ? `${unconfirmedFactsCount} 项待核实` : "全部已核实"}
                </span>
              </div>

              {(project.fact_checks || []).length === 0 ? (
                <div style={{ fontSize: 11.5, color: "var(--text-sub)" }}>
                  当口述中涉及价格、店名、地点等客观事实时，系统将在此自动提取供您核实，防止 AI 编造信息。
                </div>
              ) : (
                (project.fact_checks || []).map((f) => (
                  <div
                    key={f.fact_id}
                    style={{
                      background: "var(--bg-input)",
                      padding: 8,
                      borderRadius: 7,
                      display: "grid",
                      gap: 5,
                      border: `1px solid ${f.confirmed ? "var(--border)" : "var(--warn)"}`,
                    }}
                  >
                    <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11 }}>
                      <span style={{ color: "var(--text-sub)" }}>{f.label}</span>
                      <span style={{ color: f.confirmed ? "var(--ok)" : "var(--warn)" }}>
                        {f.confirmed ? "✓ 已核实" : "待确认"}
                      </span>
                    </div>
                    <div style={{ display: "flex", gap: 5 }}>
                      <input
                        className="input"
                        style={{ padding: "4px 7px", fontSize: 12 }}
                        value={factDrafts[f.fact_id] ?? ""}
                        onChange={(e) => setFactDrafts((prev) => ({ ...prev, [f.fact_id]: e.target.value }))}
                      />
                      <button className="btn btn-primary btn-sm" onClick={() => handleConfirmFact(f.fact_id)}>
                        确认
                      </button>
                    </div>
                  </div>
                ))
              )}

              {/* 快捷口述文本提取入口 */}
              <div style={{ display: "flex", gap: 5 }}>
                <input
                  className="input"
                  style={{ fontSize: 11.5, padding: "5px 8px" }}
                  placeholder="补充口述原话（如：招牌牛肉饭38元）提取事实..."
                  value={narrationText}
                  onChange={(e) => setNarrationText(e.target.value)}
                />
                <button
                  className="btn btn-sm"
                  disabled={parsingNarration || !narrationText.trim()}
                  onClick={handleParseNarration}
                >
                  提取
                </button>
              </div>
            </div>

            {/* 镜头逐句字幕编辑列表 */}
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <span style={{ fontSize: 12, fontWeight: 600 }}>主轨镜头字幕（{project.timeline.length}）</span>
              {project.timeline.some((c) => c.subtitle_text) && (
                <button
                  className="btn btn-sm btn-danger"
                  style={{ padding: "2px 7px", fontSize: 11 }}
                  onClick={() =>
                    onApplyActions([makeAction("clear_subtitles", "清空全片画面字幕", {})], "手动清空全部字幕")
                  }
                >
                  清空字幕
                </button>
              )}
            </div>

            {project.timeline.length === 0 ? (
              <div className="card" style={{ fontSize: 11.5, color: "var(--text-sub)" }}>
                时间线暂无片段。在右侧 AI 导演框输入剪辑指令即可一键排片。
              </div>
            ) : (
              project.timeline.map((c, idx) => {
                let startAcc = 0;
                for (let i = 0; i < idx; i++) startAcc += project.timeline[i].effective_duration;
                return (
                  <div
                    key={c.clip_id}
                    className={`card ${selectedId === c.clip_id ? "active" : ""}`}
                    style={{ padding: 8, display: "grid", gap: 5 }}
                    onClick={() => {
                      onSelectEntity("clip", c.clip_id, `在字幕列表选中了第 ${idx + 1} 镜`);
                      onSeek(Number(startAcc.toFixed(2)));
                    }}
                  >
                    <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11, color: "var(--text-sub)" }}>
                      <span>
                        #{idx + 1} {c.clip_id}
                      </span>
                      <span>
                        {startAcc.toFixed(1)}s ~ {(startAcc + c.effective_duration).toFixed(1)}s
                      </span>
                    </div>
                    <div style={{ display: "flex", gap: 5 }}>
                      <input
                        className="input"
                        style={{ padding: "4px 7px", fontSize: 12 }}
                        placeholder="无画面字幕（输入后点保存）"
                        value={subDrafts[c.clip_id] ?? ""}
                        onChange={(e) => setSubDrafts((prev) => ({ ...prev, [c.clip_id]: e.target.value }))}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") handleSaveClipSubtitle(c.clip_id);
                        }}
                      />
                      <button
                        className="btn btn-sm"
                        onClick={(e) => {
                          e.stopPropagation();
                          handleSaveClipSubtitle(c.clip_id);
                        }}
                      >
                        保存
                      </button>
                    </div>
                  </div>
                );
              })
            )}
          </div>
          );
        })()}

        {/* ==================== Tab 4: AI 拍摄策划与缺口检测 ==================== */}
        {activeTab === "plan" && (
          <div style={{ display: "grid", gap: 10 }}>
            <div className="card" style={{ display: "grid", gap: 7 }}>
              <div style={{ fontWeight: 600, fontSize: 12.5 }}>📋 AI 拍摄策划清单</div>
              <div style={{ display: "flex", gap: 5 }}>
                <input
                  className="input"
                  style={{ fontSize: 11.5, padding: "5px 8px" }}
                  placeholder="补充拍摄主题（如：雪山日照金山+营地咖啡）"
                  value={planHint}
                  onChange={(e) => setPlanHint(e.target.value)}
                />
                <button className="btn btn-primary btn-sm" disabled={planning} onClick={handleRegeneratePlan}>
                  {planning ? "生成中" : "策划"}
                </button>
              </div>
              <button className="btn btn-sm" onClick={handleCheckGaps}>
                🔎 检测当前素材景别缺口
              </button>
            </div>

            {gapSuggestions.length > 0 && (
              <div className="card" style={{ borderColor: "var(--primary)", fontSize: 11.5, display: "grid", gap: 4 }}>
                <strong>💡 素材覆盖诊断（已覆盖：{coveredScales.join(" / ") || "暂无"}）</strong>
                {gapSuggestions.map((s, i) => (
                  <div key={i} style={{ color: "var(--text-sub)" }}>
                    • {s}
                  </div>
                ))}
              </div>
            )}

            {(project.shot_plan || []).length === 0 ? (
              <div className="card" style={{ fontSize: 11.5, color: "var(--text-sub)" }}>
                当前草稿未启用拍摄清单。点击上方「策划」可根据主题生成远景/中景/特写分镜建议。
              </div>
            ) : (
              (project.shot_plan || []).map((item) => (
                <label
                  key={item.plan_id}
                  className="card"
                  style={{
                    display: "flex",
                    alignItems: "flex-start",
                    gap: 8,
                    cursor: "pointer",
                    opacity: item.completed ? 0.6 : 1,
                  }}
                >
                  <input
                    type="checkbox"
                    checked={item.completed}
                    onChange={(e) => handleTogglePlanItem(item.plan_id, e.target.checked)}
                    style={{ marginTop: 3 }}
                  />
                  <div style={{ flex: 1, fontSize: 12 }}>
                    <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 2 }}>
                      <span className="badge badge-info">{item.shot_scale}</span>
                      <span style={{ fontSize: 10.5, color: "var(--text-muted)" }}>建议 {item.suggested_sec}s</span>
                    </div>
                    <div style={{ textDecoration: item.completed ? "line-through" : "none" }}>{item.description}</div>
                  </div>
                </label>
              ))
            )}
          </div>
        )}
      </div>
    </aside>
  );
};
