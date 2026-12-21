import React, { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api/client";
import { AiSettingsModal } from "./components/AiSettingsModal";
import { CopilotPanel } from "./components/CopilotPanel";
import { ExportVideoModal, MetricsModal } from "./components/ExportAndMetricsModal";
import { LauncherHome, THEME_OPTIONS, type ThemeKey } from "./components/LauncherHome";
import { MultiTrackTimeline } from "./components/MultiTrackTimeline";
import { ResourceSidebar, type ResourceTab } from "./components/ResourceSidebar";
import { StudioPlayer } from "./components/StudioPlayer";
import type { EDLProject, EditAction, ProjectSummary, UIStateSnapshot } from "./types/edl";

const VALID_THEMES: ThemeKey[] = ["cloud-blue", "terracotta", "sage", "obsidian"];

export const App: React.FC = () => {
  const [themeMode, setThemeMode] = useState<ThemeKey>(() => {
    const saved = localStorage.getItem("jianyi_theme_v4") as ThemeKey | null;
    return saved && VALID_THEMES.includes(saved) ? saved : "cloud-blue";
  });

  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [currentProject, setCurrentProject] = useState<EDLProject | null>(null);
  const [activeTab, setActiveTab] = useState<ResourceTab>("assets");

  // 左侧父子导航栏、子功能抽屉、右侧 AI 栏独立收起状态（任何一栏收起，中间自动 100% 铺满）
  const [navCollapsed, setNavCollapsed] = useState<boolean>(false);
  const [drawerCollapsed, setDrawerCollapsed] = useState<boolean>(false);
  const [aiCollapsed, setAiCollapsed] = useState<boolean>(false);
  const [openGroups, setOpenGroups] = useState<Record<string, boolean>>({
    g1: true,
    g2: true,
    g3: true,
  });

  // 播放与工作台机制 A 状态
  const [playheadSec, setPlayheadSec] = useState<number>(0);
  const [isPlaying, setIsPlaying] = useState<boolean>(false);
  const [selectedType, setSelectedType] = useState<string>("");
  const [selectedId, setSelectedId] = useState<string>("");

  // 顶部弹窗与状态提示
  const [aiModalOpen, setAiModalOpen] = useState(false);
  const [exportModalOpen, setExportModalOpen] = useState(false);
  const [metricsModalOpen, setMetricsModalOpen] = useState(false);
  const [aiOnline, setAiOnline] = useState(false);
  const [aiCaps, setAiCaps] = useState<string[]>([]);
  const [toastMsg, setToastMsg] = useState<string>("");
  const toastTimerRef = useRef<number | null>(null);
  const uiSyncTimerRef = useRef<number | null>(null);

  useEffect(() => {
    document.body.setAttribute("data-theme", themeMode);
    localStorage.setItem("jianyi_theme_v4", themeMode);
  }, [themeMode]);

  const notify = useCallback((msg: string) => {
    setToastMsg(msg);
    if (toastTimerRef.current) window.clearTimeout(toastTimerRef.current);
    toastTimerRef.current = window.setTimeout(() => setToastMsg(""), 3400);
  }, []);

  const refreshAiStatus = useCallback(() => {
    api
      .getAiSettings()
      .then((d) => {
        setAiOnline(Boolean(d.has_api_key));
        const caps: string[] = [];
        if (d.is_chat_ready) caps.push("Chat");
        if (d.is_vlm_ready) caps.push("VLM");
        if (d.is_asr_ready) caps.push("ASR");
        setAiCaps(caps.length ? caps : ["LLM"]);
      })
      .catch(() => {});
  }, []);

  const refreshProjectList = useCallback(() => {
    api
      .listProjects()
      .then(setProjects)
      .catch(() => {});
  }, []);

  useEffect(() => {
    refreshProjectList();
    refreshAiStatus();
  }, [refreshProjectList, refreshAiStatus]);

  useEffect(() => {
    if (!currentProject || currentProject.ai_perception_state !== "indexing") return;
    const timer = window.setInterval(() => {
      api
        .getProject(currentProject.project_id)
        .then((latest) => setCurrentProject(latest))
        .catch(() => {});
    }, 2500);
    return () => window.clearInterval(timer);
  }, [currentProject?.project_id, currentProject?.ai_perception_state]);

  const scheduleUiSync = useCallback(
    (pid: string, nextSnap: Partial<UIStateSnapshot> & { manual_op_note?: string }) => {
      if (uiSyncTimerRef.current) window.clearTimeout(uiSyncTimerRef.current);
      uiSyncTimerRef.current = window.setTimeout(() => {
        api.syncUiState(pid, nextSnap).catch(() => {});
      }, 260);
    },
    []
  );

  const handleOpenProject = async (pid: string) => {
    try {
      const proj = await api.getProject(pid);
      setIsPlaying(false);
      setPlayheadSec(0);
      setSelectedType("");
      setSelectedId("");
      setActiveTab("assets");
      setDrawerCollapsed(false);
      setCurrentProject(proj);
    } catch (err) {
      notify(`打开草稿失败：${(err as Error).message}`);
    }
  };

  const handleProjectCreated = (proj: EDLProject, openPlanTab = false) => {
    setIsPlaying(false);
    setPlayheadSec(0);
    setSelectedType("");
    setSelectedId("");
    setActiveTab(openPlanTab ? "plan" : "assets");
    setDrawerCollapsed(false);
    setCurrentProject(proj);
    refreshProjectList();
  };

  const handleDeleteProject = async (pid: string) => {
    try {
      await api.deleteProject(pid);
      refreshProjectList();
      notify("已删除草稿并清理本地缓存");
    } catch (err) {
      notify(`删除失败：${(err as Error).message}`);
    }
  };

  const handleBackToLauncher = () => {
    setIsPlaying(false);
    setCurrentProject(null);
    refreshProjectList();
  };

  const handleSelectEntity = useCallback(
    (type: "asset" | "clip" | "pip" | "subtitle" | "", id: string, manualOpNote?: string) => {
      setSelectedType(type);
      setSelectedId(id);
      if (currentProject) {
        const activeTrack =
          type === "pip" ? "pip" : type === "subtitle" ? "subtitle" : "main";
        scheduleUiSync(currentProject.project_id, {
          playhead_sec: playheadSec,
          selected_type: type,
          selected_id: id,
          active_track: activeTrack,
          manual_op_note: manualOpNote,
        });
      }
    },
    [currentProject, playheadSec, scheduleUiSync]
  );

  const handlePlayheadChange = useCallback(
    (sec: number, syncNote?: string) => {
      setPlayheadSec(sec);
      if (currentProject && (!isPlaying || syncNote)) {
        scheduleUiSync(currentProject.project_id, {
          playhead_sec: sec,
          selected_type: selectedType,
          selected_id: selectedId,
          manual_op_note: syncNote,
        });
      }
    },
    [currentProject, isPlaying, selectedType, selectedId, scheduleUiSync]
  );

  const handleApplyActions = useCallback(
    async (actions: EditAction[], instruction: string) => {
      if (!currentProject) return;
      try {
        const res = await api.applyActions(
          currentProject.project_id,
          actions,
          instruction,
          currentProject.state_revision
        );
        setCurrentProject(res.edl);
        if (res.warnings?.length) {
          notify(res.warnings.join("；"));
        }
      } catch (err) {
        notify((err as Error).message);
        api
          .getProject(currentProject.project_id)
          .then(setCurrentProject)
          .catch(() => {});
      }
    },
    [currentProject, notify]
  );

  const handleUndoStep = async () => {
    if (!currentProject || currentProject.version <= 1) return;
    try {
      const targetV = currentProject.version - 1;
      const res = await api.rollbackVersion(currentProject.project_id, targetV);
      setCurrentProject(res.edl);
      notify(`已撤销至版本 v${targetV}`);
    } catch (err) {
      notify(`回退失败：${(err as Error).message}`);
    }
  };

  const handleSwitchRatio = async (ratio: string) => {
    if (!currentProject || currentProject.aspect_ratio === ratio) return;
    await handleApplyActions(
      [
        {
          action_id: `act_ratio_${Date.now()}`,
          action_type: "update_project_settings",
          description: `切换画幅比例为 ${ratio}`,
          params: { aspect_ratio: ratio },
          enabled: true,
        },
      ],
      `切换画幅为 ${ratio}`
    );
  };

  const handleSelectNavTab = (tab: ResourceTab) => {
    setActiveTab(tab);
    setDrawerCollapsed(false);
  };

  const toggleGroup = (g: string) => {
    setOpenGroups((prev) => ({ ...prev, [g]: !prev[g] }));
  };

  const uiStateSnapshot: UIStateSnapshot = {
    playhead_sec: Number(playheadSec.toFixed(2)),
    selected_type: selectedType,
    selected_id: selectedId,
    active_track: selectedType === "pip" ? "pip" : selectedType === "subtitle" ? "subtitle" : "main",
  };

  const unconfirmedFactsCount = (currentProject?.fact_checks || []).filter((f) => !f.confirmed).length;

  return (
    <>
      {toastMsg && <div className="toast-pill">💡 {toastMsg}</div>}

      {!currentProject ? (
        <LauncherHome
          projects={projects}
          themeMode={themeMode}
          onChangeTheme={setThemeMode}
          aiOnline={aiOnline}
          aiCaps={aiCaps}
          onOpenAiSettings={() => setAiModalOpen(true)}
          onOpenProject={handleOpenProject}
          onProjectCreated={handleProjectCreated}
          onDeleteProject={handleDeleteProject}
          notify={notify}
        />
      ) : (
        <div className="fused-shell">
          {/* 1. 左侧可收起父子级树形导航栏 */}
          <aside className={`nav-sidebar ${navCollapsed ? "collapsed" : ""}`}>
            <div className="nav-brand-head">
              <div className="brand-row" style={{ minWidth: 0 }}>
                <div className="brand-logo">🎬</div>
                <div style={{ minWidth: 0 }}>
                  <div style={{ fontWeight: 800, fontSize: 13.5, whiteSpace: "nowrap" }}>简忆 · JianYi</div>
                  <div style={{ fontSize: 10.5, color: "var(--text-muted)", whiteSpace: "nowrap" }}>
                    AI 导演剪辑工作台
                  </div>
                </div>
              </div>
              <button
                className="icon-toggle-btn"
                title="收起左侧导航栏（工作台自动铺满全屏）"
                onClick={() => setNavCollapsed(true)}
              >
                ◀
              </button>
            </div>

            <div className="nav-tree-scroll">
              {/* 父菜单 1：素材与筹备 */}
              <div>
                <button className="parent-btn" onClick={() => toggleGroup("g1")}>
                  <span>📁 素材与筹备</span>
                  <span className={`nav-chev ${openGroups.g1 ? "open" : ""}`}>▶</span>
                </button>
                <div className={`sub-tree ${openGroups.g1 ? "" : "closed"}`}>
                  <button
                    className={`sub-btn ${activeTab === "assets" ? "active" : ""}`}
                    onClick={() => handleSelectNavTab("assets")}
                  >
                    <span>🎞️ 实拍素材库</span>
                    <span className="badge badge-info">{currentProject.assets.length}</span>
                  </button>
                  <button
                    className={`sub-btn ${activeTab === "audio" ? "active" : ""}`}
                    onClick={() => handleSelectNavTab("audio")}
                  >
                    <span>🎵 音频与 BGM</span>
                  </button>
                  <button
                    className={`sub-btn ${activeTab === "plan" ? "active" : ""}`}
                    onClick={() => handleSelectNavTab("plan")}
                  >
                    <span>📋 AI 拍摄策划</span>
                  </button>
                </div>
              </div>

              {/* 父菜单 2：AI 创意包装（6 大开源能力适配器直达） */}
              <div>
                <button className="parent-btn" onClick={() => toggleGroup("g2")}>
                  <span>✨ AI 创意包装</span>
                  <span className={`nav-chev ${openGroups.g2 ? "open" : ""}`}>▶</span>
                </button>
                <div className={`sub-tree ${openGroups.g2 ? "" : "closed"}`}>
                  <button
                    className={`sub-btn ${activeTab === "doodle" ? "active" : ""}`}
                    onClick={() => handleSelectNavTab("doodle")}
                  >
                    <span>🖍️ 手绘片头</span>
                  </button>
                  <button
                    className={`sub-btn ${activeTab === "style" ? "active" : ""}`}
                    onClick={() => handleSelectNavTab("style")}
                  >
                    <span>🎨 画面风格</span>
                  </button>
                  <button
                    className={`sub-btn ${activeTab === "shot" ? "active" : ""}`}
                    onClick={() => handleSelectNavTab("shot")}
                  >
                    <span>🎥 镜头配方</span>
                  </button>
                  <button
                    className={`sub-btn ${activeTab === "motion" ? "active" : ""}`}
                    onClick={() => handleSelectNavTab("motion")}
                  >
                    <span>✨ 动态花字</span>
                  </button>
                  <button
                    className={`sub-btn ${activeTab === "beat" ? "active" : ""}`}
                    onClick={() => handleSelectNavTab("beat")}
                  >
                    <span>🥁 节奏卡点</span>
                  </button>
                  <button
                    className={`sub-btn ${activeTab === "audit" ? "active" : ""}`}
                    onClick={() => handleSelectNavTab("audit")}
                  >
                    <span>🛡️ 连贯体检</span>
                  </button>
                </div>
              </div>

              {/* 父菜单 3：口述与事实核对 */}
              <div>
                <button className="parent-btn" onClick={() => toggleGroup("g3")}>
                  <span>💬 口述与核对</span>
                  <span className={`nav-chev ${openGroups.g3 ? "open" : ""}`}>▶</span>
                </button>
                <div className={`sub-tree ${openGroups.g3 ? "" : "closed"}`}>
                  <button
                    className={`sub-btn ${activeTab === "subtitles" ? "active" : ""}`}
                    onClick={() => handleSelectNavTab("subtitles")}
                  >
                    <span>📝 字幕与事实卡</span>
                    {unconfirmedFactsCount > 0 && (
                      <span className="badge badge-warn">{unconfirmedFactsCount}</span>
                    )}
                  </button>
                </div>
              </div>
            </div>

            {/* 侧栏底部 4 套主题一键切换 */}
            <div className="nav-theme-grid">
              {THEME_OPTIONS.map((t) => (
                <button
                  key={t.id}
                  className={`theme-pill ${themeMode === t.id ? "active" : ""}`}
                  style={{ padding: "4px 5px", fontSize: 11 }}
                  onClick={() => setThemeMode(t.id)}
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
          </aside>

          {/* 2. 右侧主工作区（无论左侧导航、抽屉、右侧 AI 栏是否收起，始终 100% 自适应铺满） */}
          <div className="studio-main-area">
            <header className="studio-topbar">
              <div className="topbar-group">
                {navCollapsed && (
                  <button
                    className="icon-toggle-btn"
                    title="展开左侧父子导航栏"
                    onClick={() => setNavCollapsed(false)}
                  >
                    ☰
                  </button>
                )}
                <button className="btn btn-sm" onClick={handleBackToLauncher}>
                  ← 草稿箱
                </button>
                <strong style={{ fontSize: 14, marginLeft: 2 }}>{currentProject.title}</strong>
                <span className="badge badge-info">v{currentProject.version}</span>
                <button
                  className="btn btn-sm"
                  disabled={currentProject.version <= 1}
                  title="回退到上一个历史版本快照"
                  onClick={handleUndoStep}
                >
                  ↩ 撤销
                </button>
              </div>

              {/* 中央：画幅比例胶囊切换 */}
              <div className="topbar-group">
                <div className="ratio-segmented">
                  {(["9:16", "16:9", "1:1"] as const).map((r) => (
                    <button
                      key={r}
                      className={currentProject.aspect_ratio === r ? "active" : ""}
                      onClick={() => handleSwitchRatio(r)}
                    >
                      {r}
                    </button>
                  ))}
                </div>
              </div>

              {/* 右侧：抽屉/AI 栏独立开关、性能监控、AI 接口、渐变主导出按钮 */}
              <div className="topbar-group">
                <button
                  className="btn btn-sm"
                  title="收起/展开左侧子功能预览抽屉"
                  onClick={() => setDrawerCollapsed((v) => !v)}
                >
                  🗂️ {drawerCollapsed ? "开抽屉" : "收抽屉"}
                </button>
                <button
                  className="btn btn-sm"
                  title="收起/展开右侧 AI 导演对话栏"
                  onClick={() => setAiCollapsed((v) => !v)}
                >
                  🤖 {aiCollapsed ? "开 AI 栏" : "收 AI 栏"}
                </button>
                <button className="btn btn-sm" onClick={() => setMetricsModalOpen(true)}>
                  📊 监控
                </button>
                <button className="btn btn-sm" onClick={() => setAiModalOpen(true)}>
                  <span
                    style={{
                      width: 7,
                      height: 7,
                      borderRadius: "50%",
                      background: aiOnline ? "var(--ok)" : "var(--warn)",
                    }}
                  />
                  AI 接口
                </button>
                <button
                  className="btn btn-primary btn-sm"
                  onClick={() => {
                    setIsPlaying(false);
                    setExportModalOpen(true);
                  }}
                >
                  🚀 导出视频
                </button>
              </div>
            </header>

            <div className="studio-flex-body">
              {/* 子功能可视化预览抽屉 */}
              <ResourceSidebar
                project={currentProject}
                activeTab={activeTab}
                collapsed={drawerCollapsed}
                onCloseDrawer={() => setDrawerCollapsed(true)}
                selectedType={selectedType}
                selectedId={selectedId}
                playheadSec={playheadSec}
                onSelectEntity={handleSelectEntity}
                onSeek={(s) => handlePlayheadChange(s, `跳转播放头至 ${s}s`)}
                onProjectUpdate={setCurrentProject}
                onApplyActions={handleApplyActions}
                notify={notify}
              />

              {/* 中央弹性列：双层实时监视器 + 四轨时间轴（自动 100% 横向铺满） */}
              <div className="studio-center-col">
                <StudioPlayer
                  project={currentProject}
                  playheadSec={playheadSec}
                  isPlaying={isPlaying}
                  selectedType={selectedType}
                  selectedId={selectedId}
                  onPlayheadChange={handlePlayheadChange}
                  onTogglePlay={(next) => setIsPlaying((prev) => (next !== undefined ? next : !prev))}
                  onSelectEntity={handleSelectEntity}
                  onUpdatePip={(pipId, patch) =>
                    handleApplyActions(
                      [
                        {
                          action_id: `act_pip_drag_${Date.now()}`,
                          action_type: "update_pip",
                          description: `调整画中画 ${pipId} 位置与大小`,
                          params: { pip_id: pipId, ...patch },
                          enabled: true,
                        },
                      ],
                      `在监视器自由调整画中画 ${pipId}`
                    )
                  }
                  onUpdateSubtitleItem={(subId, patch) =>
                    handleApplyActions(
                      [
                        {
                          action_id: `act_sub_drag_${Date.now()}`,
                          action_type: "update_subtitle_item",
                          description: `调整独立字幕 ${subId} 位置`,
                          params: { sub_id: subId, ...patch },
                          enabled: true,
                        },
                      ],
                      `在监视器拖动独立字幕 ${subId}`
                    )
                  }
                />

                <MultiTrackTimeline
                  project={currentProject}
                  playheadSec={playheadSec}
                  selectedType={selectedType}
                  selectedId={selectedId}
                  onPlayheadChange={handlePlayheadChange}
                  onSelectEntity={handleSelectEntity}
                  onApplyActions={handleApplyActions}
                  notify={notify}
                />
              </div>

              {/* 右侧可折叠常驻四层 AI 导演对话栏 */}
              <CopilotPanel
                project={currentProject}
                uiState={uiStateSnapshot}
                collapsed={aiCollapsed}
                onCollapse={() => setAiCollapsed(true)}
                onProjectUpdate={setCurrentProject}
                notify={notify}
              />
            </div>
          </div>

          <ExportVideoModal
            open={exportModalOpen}
            project={currentProject}
            onClose={() => setExportModalOpen(false)}
            onRendered={() => {
              api
                .getProject(currentProject.project_id)
                .then(setCurrentProject)
                .catch(() => {});
            }}
            notify={notify}
          />

          <MetricsModal
            open={metricsModalOpen}
            projectId={currentProject.project_id}
            onClose={() => setMetricsModalOpen(false)}
          />
        </div>
      )}

      <AiSettingsModal
        open={aiModalOpen}
        onClose={() => {
          setAiModalOpen(false);
          refreshAiStatus();
        }}
      />
    </>
  );
};

export default App;
