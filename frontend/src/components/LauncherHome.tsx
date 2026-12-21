import React, { useState } from "react";
import { api } from "../api/client";
import type { EDLProject, ProjectSummary } from "../types/edl";

export type ThemeKey = "cloud-blue" | "terracotta" | "sage" | "obsidian";

export const THEME_OPTIONS: Array<{ id: ThemeKey; name: string; dot: string }> = [
  { id: "cloud-blue", name: "云海蓝", dot: "#1A73E8" },
  { id: "terracotta", name: "陶土暖", dot: "#D96B27" },
  { id: "sage", name: "鼠尾草", dot: "#188038" },
  { id: "obsidian", name: "曜石夜", dot: "#0F172A" },
];

interface Props {
  projects: ProjectSummary[];
  themeMode: ThemeKey;
  onChangeTheme: (t: ThemeKey) => void;
  aiOnline: boolean;
  aiCaps: string[];
  onOpenAiSettings: () => void;
  onOpenProject: (pid: string) => void;
  onProjectCreated: (proj: EDLProject, openPlanTab?: boolean) => void;
  onDeleteProject: (pid: string) => void;
  notify: (msg: string) => void;
}

const THEMES = ["旅行记录", "美食探店", "日常生活", "自定义主题"];

export const LauncherHome: React.FC<Props> = ({
  projects,
  themeMode,
  onChangeTheme,
  aiOnline,
  aiCaps,
  onOpenAiSettings,
  onOpenProject,
  onProjectCreated,
  onDeleteProject,
  notify,
}) => {
  const [createOpen, setCreateOpen] = useState(false);
  const [title, setTitle] = useState("山海远行日志");
  const [scene, setScene] = useState("旅行记录");
  const [ratio, setRatio] = useState("9:16");
  const [duration, setDuration] = useState(20);
  const [busy, setBusy] = useState(false);

  const handleCreate = async (withAiPlan: boolean) => {
    if (!title.trim()) return;
    setBusy(true);
    try {
      const proj = await api.createProject({
        title: title.trim(),
        theme: scene,
        aspect_ratio: ratio,
        target_duration_sec: duration,
        generate_shot_plan: withAiPlan,
      });
      setCreateOpen(false);
      notify(
        withAiPlan
          ? `已创建「${proj.title}」并生成 AI 拍摄建议，可在左侧策划栏查看！`
          : `已创建「${proj.title}」，可直接导入视频或跟右侧 AI 导演对话开剪！`
      );
      onProjectCreated(proj, withAiPlan);
    } catch (err) {
      notify(`创建失败：${(err as Error).message}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="launcher-shell">
      <header className="launcher-header">
        <div className="brand-row">
          <div className="brand-logo">🎬</div>
          <div>
            <div style={{ fontWeight: 700, fontSize: 15.5 }}>简忆 · JianYi</div>
            <div style={{ fontSize: 11, color: "var(--text-sub)" }}>AI 导演副驾驶 × 一体化多轨视频剪辑工作台</div>
          </div>
        </div>

        <div className="topbar-group">
          <button className="btn btn-sm" onClick={onOpenAiSettings}>
            <span
              style={{
                width: 8,
                height: 8,
                borderRadius: "50%",
                background: aiOnline ? "var(--ok)" : "var(--warn)",
              }}
            />
            {aiOnline ? `AI 引擎在线 (${aiCaps.join("/")})` : "离线确定性引擎 · 点击配置模型"}
          </button>
          <div className="theme-pills">
            {THEME_OPTIONS.map((t) => (
              <button
                key={t.id}
                className={`theme-pill ${themeMode === t.id ? "active" : ""}`}
                onClick={() => onChangeTheme(t.id)}
              >
                <span
                  className="theme-dot"
                  style={{
                    background: t.dot,
                    border: t.id === "obsidian" ? "1px solid #64748B" : "none",
                  }}
                />
                {t.name}
              </button>
            ))}
          </div>
        </div>
      </header>

      <main className="launcher-main">
        {/* 醒目的剪映式「＋ 开始创作」主横幅 */}
        <section className="launcher-hero">
          <div style={{ maxWidth: 640 }}>
            <h1 style={{ margin: "0 0 8px", fontSize: 23 }}>把每一次真实经历，剪成属于你的影像故事</h1>
            <div style={{ fontSize: 13.5, color: "var(--text-sub)", lineHeight: 1.6 }}>
              左侧导入实拍素材（后台自动建多模态索引） → 右侧直接与 AI 导演多轮对话修改 → 底部多轨时间轴支持画中画、镜头间转场一键点选与 0 秒实时预览。
            </div>
          </div>
          <button className="btn btn-primary launcher-hero-btn" onClick={() => setCreateOpen(true)}>
            ＋ 开始创作
          </button>
        </section>

        {/* 最近草稿网格 */}
        <section>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14 }}>
            <h2 style={{ margin: 0, fontSize: 16 }}>本地草稿箱（{projects.length}）</h2>
            <span style={{ fontSize: 12, color: "var(--text-sub)" }}>点击任意草稿直接进入全屏四区工作台</span>
          </div>

          {projects.length === 0 ? (
            <div className="card" style={{ padding: "48px 20px", textAlign: "center", color: "var(--text-sub)" }}>
              还没有草稿，点击上方「＋ 开始创作」开启你的第一部作品吧。
            </div>
          ) : (
            <div className="drafts-grid">
              {projects.map((p) => (
                <div key={p.project_id} className="draft-card" onClick={() => onOpenProject(p.project_id)}>
                  <div className="draft-thumb">
                    {p.cover_url ? (
                      <img src={p.cover_url} alt={p.title} />
                    ) : (
                      <span style={{ fontSize: 12.5, color: "var(--text-muted)" }}>🎬 点击进入工作台导入素材</span>
                    )}
                    <span className="draft-thumb-pill">
                      {p.aspect_ratio} · 素材 {p.assets_count} 段 · {p.clips_count} 镜
                      {p.pip_count ? ` · 画中画 ${p.pip_count}` : ""}
                    </span>
                  </div>
                  <div className="draft-body">
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                      <strong style={{ fontSize: 14.5, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                        {p.title}
                      </strong>
                      <span className="badge badge-info">v{p.version}</span>
                    </div>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", fontSize: 11.5, color: "var(--text-sub)" }}>
                      <span>
                        {p.theme} · {p.total_duration_sec > 0 ? `${p.total_duration_sec}s` : `目标 ${p.target_duration_sec}s`}
                      </span>
                      <button
                        className="btn btn-sm btn-danger"
                        style={{ padding: "2px 7px", fontSize: 11 }}
                        onClick={(e) => {
                          e.stopPropagation();
                          onDeleteProject(p.project_id);
                        }}
                      >
                        删除
                      </button>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      </main>

      {/* 新建创作任务弹窗（保留双路径：直接进入剪辑台 vs 生成 AI 拍摄清单） */}
      {createOpen && (
        <div className="modal-backdrop" onClick={() => !busy && setCreateOpen(false)}>
          <div className="modal-box" onClick={(e) => e.stopPropagation()}>
            <h3 style={{ marginTop: 0, marginBottom: 14 }}>🎬 新建视频剪辑草稿</h3>
            <div style={{ display: "grid", gap: 12 }}>
              <label>
                <div style={{ fontSize: 12, color: "var(--text-sub)", marginBottom: 4 }}>草稿名称</div>
                <input
                  className="input"
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  placeholder="例如：川西雪山旅行短片"
                />
              </label>

              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
                <label>
                  <div style={{ fontSize: 12, color: "var(--text-sub)", marginBottom: 4 }}>创作场景</div>
                  <select className="select" value={scene} onChange={(e) => setScene(e.target.value)}>
                    {THEMES.map((t) => (
                      <option key={t} value={t}>{t}</option>
                    ))}
                  </select>
                </label>

                <label>
                  <div style={{ fontSize: 12, color: "var(--text-sub)", marginBottom: 4 }}>默认画幅比例</div>
                  <select className="select" value={ratio} onChange={(e) => setRatio(e.target.value)}>
                    <option value="9:16">9:16 竖屏（抖音/小红书）</option>
                    <option value="16:9">16:9 横屏（B站/宽屏）</option>
                    <option value="1:1">1:1 方形</option>
                  </select>
                </label>
              </div>

              <label>
                <div style={{ fontSize: 12, color: "var(--text-sub)", marginBottom: 4 }}>
                  目标短片时长：<strong>{duration} 秒</strong>
                </div>
                <input
                  type="range"
                  min={6}
                  max={60}
                  value={duration}
                  onChange={(e) => setDuration(Number(e.target.value))}
                  style={{ width: "100%" }}
                />
              </label>

              <div style={{ display: "flex", gap: 8, marginTop: 6, flexWrap: "wrap" }}>
                <button
                  className="btn btn-primary"
                  style={{ flex: 1, padding: "10px 14px" }}
                  disabled={busy || !title.trim()}
                  onClick={() => handleCreate(false)}
                >
                  {busy ? "创建中..." : "🚀 创建并直接进剪辑台"}
                </button>
                <button
                  className="btn"
                  style={{ flex: 1, padding: "10px 14px" }}
                  disabled={busy || !title.trim()}
                  onClick={() => handleCreate(true)}
                >
                  {busy ? "策划中..." : "📋 创建并生成 AI 拍摄建议"}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
