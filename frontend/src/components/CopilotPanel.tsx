import React, { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api/client";
import type {
  CopilotMessage,
  EDLProject,
  EditAction,
  ProjectMemoryData,
  UIStateSnapshot,
  UserPreferencesData,
} from "../types/edl";

interface Props {
  project: EDLProject;
  uiState: UIStateSnapshot;
  collapsed?: boolean;
  onCollapse?: () => void;
  onProjectUpdate: (proj: EDLProject) => void;
  notify: (msg: string) => void;
}

const QUICK_PROMPTS = [
  { label: "🎬 全素材导演粗剪", text: "帮我把所有可用素材剪成一条节奏明快的短片，长镜头拆开穿插，加上柔和叠化转场" },
  { label: "🔎 找最佳开场3镜", text: "帮我从素材库找出最适合做开场的三个镜头，并说明原因" },
  { label: "✂ 把它缩短1.5秒", text: "把它缩短1.5秒" },
  { label: "◐ 全片柔和叠化", text: "把所有镜头接缝加上柔和叠化转场" },
  { label: "🖼️ 在这里加画中画", text: "在这里加一个右上角画中画特写" },
  { label: "🧹 清理抖动废片", text: "帮我先出个修改方案：删掉模糊抖动的镜头，并把开头提速到1.25倍" },
];

export const CopilotPanel: React.FC<Props> = ({
  project,
  uiState,
  collapsed = false,
  onCollapse,
  onProjectUpdate,
  notify,
}) => {
  const [messages, setMessages] = useState<CopilotMessage[]>([]);
  const [inputText, setInputText] = useState("");
  const [sending, setSending] = useState(false);
  const [executionMode, setExecutionMode] = useState<"auto" | "propose">("auto");
  const [expandedDetailIds, setExpandedDetailIds] = useState<Record<string, boolean>>({});
  const [busyMsgId, setBusyMsgId] = useState<string>("");

  // 机制 B：局部采纳卡片的本地可勾选、可调参副本
  const [proposalDrafts, setProposalDrafts] = useState<Record<string, EditAction[]>>({});

  // 双层记忆管理弹窗状态
  const [memoryOpen, setMemoryOpen] = useState(false);
  const [memoryTab, setMemoryTab] = useState<"project" | "global">("project");
  const [projMem, setProjMem] = useState<ProjectMemoryData>({
    style_constraints: [],
    pacing_note: "",
    transition_note: "",
    subtitle_note: "",
  });
  const [userPrefs, setUserPrefs] = useState<UserPreferencesData>({
    default_aspect_ratio: "9:16",
    default_subtitle_mode: "none",
    pacing_habit: "自然流畅",
    transition_habit: "克制硬切为主",
    default_bgm_ducking: true,
    default_keep_original_audio: true,
    preferred_execution_mode: "auto",
    custom_rules: [],
  });
  const [newProjRule, setNewProjRule] = useState("");
  const [newGlobalRule, setNewGlobalRule] = useState("");

  const streamEndRef = useRef<HTMLDivElement | null>(null);

  // 加载当前项目的历史对话与项目记忆
  useEffect(() => {
    let cancelled = false;
    api
      .getCopilotHistory(project.project_id)
      .then((res) => {
        if (cancelled) return;
        setMessages(res.messages || []);
        if (res.project_memory) setProjMem(res.project_memory);
        const drafts: Record<string, EditAction[]> = {};
        (res.messages || []).forEach((m) => {
          if ((m.mode === "proposal" || m.mode === "conflict") && m.actions?.length) {
            drafts[m.message_id] = m.actions.map((a) => ({
              ...a,
              params: { ...(a.params || {}) },
            }));
          }
        });
        setProposalDrafts(drafts);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [project.project_id]);

  useEffect(() => {
    streamEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages.length, sending]);

  // 三态 AI 感知指示器计算
  const perceptionBadge = useMemo(() => {
    if (sending || project.ai_perception_state === "reasoning") {
      return {
        dotColor: "#A855F7",
        bg: "rgba(168, 85, 247, 0.16)",
        text: "✨ 深度推理中...",
        title: "正在结合 10 维工程上下文理解意图并生成受约束剪辑操作",
      };
    }
    if (project.ai_perception_state === "indexing") {
      return {
        dotColor: "#38BDF8",
        bg: "rgba(56, 189, 248, 0.16)",
        text: "🔵 后台索引中 (L1→L2)",
        title: "后台正在抽帧体检与建立跨模态素材索引，不阻塞手动剪辑",
      };
    }
    return {
      dotColor: "var(--ok)",
      bg: "rgba(34, 197, 94, 0.14)",
      text: `🟢 实时同步 · rev #${project.state_revision || 1}`,
      title: "工程快照与 AI 上下文实时对齐（0 Token 消耗）",
    };
  }, [sending, project.ai_perception_state, project.state_revision]);

  // 机制 A：可视化展示当前 AI 感知到的指代对象（“它 / 这里”）
  const deicticHint = useMemo(() => {
    const timeTag = `播放头 ${uiState.playhead_sec.toFixed(1)}s`;
    if (uiState.selected_type === "clip" && uiState.selected_id) {
      const idx = project.timeline.findIndex((c) => c.clip_id === uiState.selected_id);
      return `${timeTag} · 已选主轨 #${idx >= 0 ? idx + 1 : ""} (${uiState.selected_id})`;
    }
    if (uiState.selected_type === "pip" && uiState.selected_id) {
      return `${timeTag} · 已选画中画 (${uiState.selected_id})`;
    }
    if (uiState.selected_type === "asset" && uiState.selected_id) {
      const a = project.assets.find((x) => x.asset_id === uiState.selected_id);
      return `${timeTag} · 已选素材「${a?.filename || uiState.selected_id}」`;
    }
    return `${timeTag} · 全片上下文就绪`;
  }, [uiState, project.timeline, project.assets]);

  const upsertMessage = (updated: CopilotMessage) => {
    setMessages((prev) => {
      const idx = prev.findIndex((m) => m.message_id === updated.message_id);
      if (idx >= 0) {
        const copy = [...prev];
        copy[idx] = updated;
        return copy;
      }
      return [...prev, updated];
    });
    if ((updated.mode === "proposal" || updated.mode === "conflict") && updated.actions?.length) {
      setProposalDrafts((prev) => ({
        ...prev,
        [updated.message_id]: updated.actions!.map((a) => ({
          ...a,
          params: { ...(a.params || {}) },
        })),
      }));
    }
  };

  const handleSend = async (overrideText?: string) => {
    const text = (overrideText ?? inputText).trim();
    if (!text || sending) return;
    if (!overrideText) setInputText("");

    const tempUserMsg: CopilotMessage = {
      message_id: `local_${Date.now()}`,
      timestamp: new Date().toISOString(),
      role: "user",
      mode: "user",
      content: text,
    };
    setMessages((prev) => [...prev, tempUserMsg]);
    setSending(true);

    try {
      const res = await api.copilotChat(project.project_id, {
        message: text,
        base_revision: project.state_revision,
        execution_mode: executionMode,
        ui_state: uiState,
      });
      onProjectUpdate(res.edl);
      upsertMessage(res.message);
    } catch (err) {
      notify(`AI 导演响应失败：${(err as Error).message}`);
    } finally {
      setSending(false);
    }
  };

  // 一键撤回某次 AI 已执行的修改
  const handleRevert = async (msg: CopilotMessage) => {
    if (busyMsgId) return;
    setBusyMsgId(msg.message_id);
    try {
      const res = await api.revertCopilotMessage(project.project_id, msg.message_id);
      onProjectUpdate(res.edl);
      upsertMessage(res.message);
      notify(`已一键撤回该次修改，时间轴恢复至 v${res.restored_version}`);
    } catch (err) {
      notify(`撤回失败：${(err as Error).message}`);
    } finally {
      setBusyMsgId("");
    }
  };

  // 机制 B：更新局部采纳卡片中某一项的勾选或参数
  const updateDraftAction = (
    msgId: string,
    index: number,
    updater: (act: EditAction) => EditAction
  ) => {
    setProposalDrafts((prev) => {
      const list = [...(prev[msgId] || [])];
      if (!list[index]) return prev;
      list[index] = updater(list[index]);
      return { ...prev, [msgId]: list };
    });
  };

  // 机制 B：单项重新生成
  const handleRegenerateItem = async (msgId: string, actionIndex: number) => {
    if (busyMsgId) return;
    setBusyMsgId(`${msgId}_${actionIndex}`);
    try {
      const res = await api.regenerateProposalItem(project.project_id, {
        message_id: msgId,
        action_index: actionIndex,
      });
      upsertMessage(res.message);
      notify(`已重新生成第 ${actionIndex + 1} 项建议参数`);
    } catch (err) {
      notify(`单项重生成失败：${(err as Error).message}`);
    } finally {
      setBusyMsgId("");
    }
  };

  // 机制 B：提交应用用户勾选的局部修改方案
  const handleApplyPartial = async (msgId: string) => {
    const actions = proposalDrafts[msgId] || [];
    const enabledCount = actions.filter((a) => a.enabled).length;
    if (enabledCount === 0) {
      notify("请至少勾选 1 项要采纳的修改操作");
      return;
    }
    setBusyMsgId(msgId);
    try {
      const res = await api.applyPartialProposal(project.project_id, {
        message_id: msgId,
        actions,
        base_revision: project.state_revision,
      });
      onProjectUpdate(res.edl);
      upsertMessage(res.message);
      notify(`已成功应用所选的 ${res.applied.length} 项修改`);
    } catch (err) {
      notify(`应用方案失败：${(err as Error).message}`);
    } finally {
      setBusyMsgId("");
    }
  };

  // 打开双层记忆弹窗时拉取最新数据
  const openMemoryModal = async () => {
    setMemoryOpen(true);
    try {
      const [pm, up] = await Promise.all([
        api.getProjectMemory(project.project_id),
        api.getUserPreferences(),
      ]);
      setProjMem(pm);
      setUserPrefs(up);
    } catch {
      // ignore
    }
  };

  const handleSaveProjectMemory = async (
    override?: Partial<ProjectMemoryData> & { promote_to_global_rule?: string; clear_chat_history?: boolean }
  ) => {
    try {
      const payload = { ...projMem, ...(override || {}) };
      const saved = await api.updateProjectMemory(project.project_id, payload);
      setProjMem(saved);
      if (override?.clear_chat_history) {
        setMessages([]);
        notify("已清空当前项目对话历史");
      } else if (override?.promote_to_global_rule) {
        const up = await api.getUserPreferences();
        setUserPrefs(up);
        notify("已将该条约束升级为跨项目长期个人偏好");
      } else {
        notify("已保存当前项目风格记忆");
      }
    } catch (err) {
      notify(`保存项目记忆失败：${(err as Error).message}`);
    }
  };

  const handleSaveUserPrefs = async (override?: Partial<UserPreferencesData>) => {
    try {
      const payload = { ...userPrefs, ...(override || {}) };
      const saved = await api.updateUserPreferences(payload);
      setUserPrefs(saved);
      notify("已更新跨项目长期个人偏好");
    } catch (err) {
      notify(`保存个人偏好失败：${(err as Error).message}`);
    }
  };

  return (
    <aside className={`copilot-col ${collapsed ? "collapsed" : ""}`}>
      {/* 顶部栏：标题 + 三态感知胶囊 + 执行模式切换 + 记忆按钮 + 折叠按钮 */}
      <div className="copilot-header">
        <div style={{ display: "flex", flexDirection: "column", gap: 3 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
            <strong style={{ fontSize: 13.5 }}>🤖 AI 导演副驾驶</strong>
            <span
              className="badge"
              style={{
                background: perceptionBadge.bg,
                color: perceptionBadge.dotColor,
                fontSize: 10.5,
              }}
              title={perceptionBadge.title}
            >
              {perceptionBadge.text}
            </span>
          </div>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 5 }}>
          <button
            className="btn btn-sm"
            style={{ padding: "3px 7px", fontSize: 11 }}
            title="切换：单步低风险指令直接改时间轴 vs 始终先出勾选方案"
            onClick={() => setExecutionMode((m) => (m === "auto" ? "propose" : "auto"))}
          >
            {executionMode === "auto" ? "⚡ 直接执行" : "☑️ 先出方案"}
          </button>
          <button
            className="btn btn-sm"
            style={{ padding: "3px 7px", fontSize: 11 }}
            title="查看与编辑项目记忆 vs 跨项目个人偏好"
            onClick={openMemoryModal}
          >
            🧠 记忆
          </button>
          {onCollapse && (
            <button
              className="icon-toggle-btn"
              title="折叠右侧 AI 导演栏（释放全屏预览）"
              onClick={onCollapse}
            >
              ▶
            </button>
          )}
        </div>
      </div>

      {/* 对话消息流 */}
      <div className="copilot-stream">
        {messages.length === 0 && (
          <div className="card" style={{ fontSize: 12, lineHeight: 1.65, display: "grid", gap: 6 }}>
            <strong>👋 你好！我是实时感知全工程的 AI 剪辑导演。</strong>
            <div style={{ color: "var(--text-sub)" }}>
              你可以随时手动拖动左侧时间轴，我会自动同步你的播放头与选中片段（0 Token 消耗）：
            </div>
            <div style={{ fontSize: 11.5, color: "var(--text-sub)", display: "grid", gap: 3 }}>
              <div>• <strong>全片编排</strong>：“把全部素材剪成 20 秒快节奏旅拍短片”</div>
              <div>• <strong>上下文指代</strong>：点选某段后说“把它缩短 1.5 秒”或“在这里加画中画”</div>
              <div>• <strong>检索与方案</strong>：“找出最适合做开场的三个镜头”</div>
            </div>
          </div>
        )}

        {messages.map((msg) => {
          const isUser = msg.role === "user";
          const detailOpen = Boolean(expandedDetailIds[msg.message_id]);
          const drafts = proposalDrafts[msg.message_id] || msg.actions || [];
          const enabledCount = drafts.filter((a) => a.enabled).length;

          return (
            <div key={msg.message_id} className={`chat-row ${isUser ? "user" : "assistant"}`}>
              <div className="chat-bubble">
                {/* 乐观锁冲突醒目横幅 */}
                {msg.mode === "conflict" && (
                  <div
                    style={{
                      background: "rgba(245, 158, 11, 0.16)",
                      border: "1px solid var(--warn)",
                      color: "var(--warn-text)",
                      borderRadius: 7,
                      padding: "6px 8px",
                      fontSize: 11.5,
                      marginBottom: 8,
                    }}
                  >
                    ⚠️ 检测到您在生成方案期间手动修改了时间轴，已拦截过期覆盖，请勾选确认需采纳的修改项：
                  </div>
                )}

                <div>{msg.content}</div>

                {/* 模式 1：已直接执行（附带「查看修改明细」与「一键撤回」按钮） */}
                {msg.mode === "executed" && (
                  <div style={{ marginTop: 8, paddingTop: 8, borderTop: "1px solid var(--border)" }}>
                    <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 6, flexWrap: "wrap" }}>
                      <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                        <button
                          className="btn btn-sm"
                          style={{ padding: "2px 8px", fontSize: 11 }}
                          onClick={() =>
                            setExpandedDetailIds((prev) => ({
                              ...prev,
                              [msg.message_id]: !prev[msg.message_id],
                            }))
                          }
                        >
                          {detailOpen ? "▴ 收起修改明细" : "📋 查看修改明细"}
                        </button>

                        {!msg.reverted ? (
                          <button
                            className="btn btn-sm btn-danger"
                            style={{ padding: "2px 8px", fontSize: 11 }}
                            disabled={
                              busyMsgId === msg.message_id ||
                              msg.version_before === undefined ||
                              msg.version_before === null
                            }
                            onClick={() => handleRevert(msg)}
                          >
                            {busyMsgId === msg.message_id ? "撤回中..." : "↩️ 一键撤回"}
                          </button>
                        ) : (
                          <span className="badge badge-warn">↩️ 已撤回该修改</span>
                        )}
                      </div>

                      {msg.version_after != null && (
                        <span className="badge badge-ok">
                          {msg.version_before != null ? `v${msg.version_before} → ` : ""}v{msg.version_after}
                        </span>
                      )}
                    </div>

                    {/* 展开的修改明细与跨轨依赖级联日志 */}
                    {detailOpen && (
                      <div
                        style={{
                          marginTop: 8,
                          background: "var(--bg-input)",
                          borderRadius: 7,
                          padding: "7px 9px",
                          fontSize: 11.5,
                          display: "grid",
                          gap: 4,
                        }}
                      >
                        {(msg.applied_summaries || []).map((s, idx) => (
                          <div key={idx} style={{ color: "var(--ok)" }}>
                            ✓ {s}
                          </div>
                        ))}
                        {(msg.cascade_notes || []).map((c, idx) => (
                          <div key={`cas_${idx}`} style={{ color: "var(--primary)" }}>
                            🔗 依赖同步：{c}
                          </div>
                        ))}
                        {(msg.warnings || []).map((w, idx) => (
                          <div key={`warn_${idx}`} style={{ color: "var(--warn-text)" }}>
                            ⚠ {w}
                          </div>
                        ))}
                        {!(msg.applied_summaries?.length || msg.cascade_notes?.length || msg.warnings?.length) && (
                          <div style={{ color: "var(--text-sub)" }}>时间轴快照已更新至最新版本。</div>
                        )}
                      </div>
                    )}
                  </div>
                )}

                {/* 模式 2：多步修改方案卡片（机制 B：支持逐项勾选、行内微调参数、单项重生成、局部应用） */}
                {(msg.mode === "proposal" || msg.mode === "conflict") && drafts.length > 0 && (
                  <div style={{ marginTop: 9, display: "grid", gap: 7 }}>
                    {drafts.map((act, idx) => {
                      const p = act.params || {};
                      const itemBusy = busyMsgId === `${msg.message_id}_${idx}`;
                      return (
                        <div
                          key={act.action_id || idx}
                          style={{
                            background: "var(--bg-input)",
                            border: `1px solid ${act.enabled ? "var(--primary)" : "var(--border)"}`,
                            borderRadius: 8,
                            padding: "7px 9px",
                            opacity: act.enabled ? 1 : 0.58,
                            display: "grid",
                            gap: 5,
                          }}
                        >
                          <div style={{ display: "flex", alignItems: "flex-start", justifyContent: "space-between", gap: 6 }}>
                            <label style={{ display: "flex", alignItems: "flex-start", gap: 6, cursor: "pointer", flex: 1 }}>
                              <input
                                type="checkbox"
                                checked={act.enabled}
                                onChange={(e) =>
                                  updateDraftAction(msg.message_id, idx, (old) => ({
                                    ...old,
                                    enabled: e.target.checked,
                                  }))
                                }
                                style={{ marginTop: 3 }}
                              />
                              <span style={{ fontSize: 12, fontWeight: 600 }}>
                                {idx + 1}. {act.description || act.action_type}
                              </span>
                            </label>

                            <button
                              className="btn btn-sm"
                              style={{ padding: "1px 6px", fontSize: 10.5 }}
                              disabled={Boolean(busyMsgId)}
                              title="让 AI 重新生成这一项的推荐参数"
                              onClick={() => handleRegenerateItem(msg.message_id, idx)}
                            >
                              {itemBusy ? "..." : "🔄 重生成"}
                            </button>
                          </div>

                          {/* 行内参数微调控件 */}
                          {act.action_type === "set_speed" && (
                            <div style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 11, paddingLeft: 20 }}>
                              <span style={{ color: "var(--text-sub)" }}>倍速参数：</span>
                              <select
                                className="select"
                                style={{ width: 92, padding: "2px 6px", fontSize: 11 }}
                                value={String(p.speed ?? 1.25)}
                                onChange={(e) =>
                                  updateDraftAction(msg.message_id, idx, (old) => ({
                                    ...old,
                                    params: { ...old.params, speed: Number(e.target.value) },
                                  }))
                                }
                              >
                                <option value="0.75">0.75x</option>
                                <option value="1">1.0x</option>
                                <option value="1.25">1.25x</option>
                                <option value="1.5">1.5x</option>
                                <option value="1.75">1.75x</option>
                                <option value="2">2.0x</option>
                              </select>
                            </div>
                          )}

                          {act.action_type === "set_transition" && (
                            <div style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 11, paddingLeft: 20 }}>
                              <span style={{ color: "var(--text-sub)" }}>转场类型：</span>
                              <select
                                className="select"
                                style={{ width: 115, padding: "2px 6px", fontSize: 11 }}
                                value={String(p.transition ?? "fade")}
                                onChange={(e) =>
                                  updateDraftAction(msg.message_id, idx, (old) => ({
                                    ...old,
                                    params: { ...old.params, transition: e.target.value },
                                  }))
                                }
                              >
                                <option value="fade">◐ 柔和叠化</option>
                                <option value="fadeblack">■ 闪黑过渡</option>
                                <option value="slide">◧ 丝滑推进</option>
                                <option value="cut">◇ 无转场硬切</option>
                              </select>
                            </div>
                          )}

                          {act.action_type === "trim_clip" && (
                            <div style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 11, paddingLeft: 20 }}>
                              <span style={{ color: "var(--text-sub)" }}>结束点 out_sec：</span>
                              <input
                                type="number"
                                step="0.2"
                                min="0.5"
                                className="input"
                                style={{ width: 76, padding: "2px 6px", fontSize: 11 }}
                                value={Number(p.out_sec ?? 2.5)}
                                onChange={(e) =>
                                  updateDraftAction(msg.message_id, idx, (old) => ({
                                    ...old,
                                    params: { ...old.params, out_sec: Number(e.target.value) },
                                  }))
                                }
                              />
                              <span>秒</span>
                            </div>
                          )}

                          {(act.action_type === "add_pip" || act.action_type === "update_pip") && (
                            <div style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 11, paddingLeft: 20 }}>
                              <span style={{ color: "var(--text-sub)" }}>画中画方位：</span>
                              <select
                                className="select"
                                style={{ width: 100, padding: "2px 6px", fontSize: 11 }}
                                value={String(p.position ?? "top-right")}
                                onChange={(e) =>
                                  updateDraftAction(msg.message_id, idx, (old) => ({
                                    ...old,
                                    params: { ...old.params, position: e.target.value },
                                  }))
                                }
                              >
                                <option value="top-right">右上角</option>
                                <option value="bottom-right">右下角</option>
                                <option value="top-left">左上角</option>
                                <option value="bottom-left">左下角</option>
                                <option value="center">居中</option>
                              </select>
                            </div>
                          )}

                          {/* 跨轨依赖连带影响提示 */}
                          {(act.cascade_effects || []).map((ce, cIdx) => (
                            <div
                              key={cIdx}
                              style={{ fontSize: 10.5, color: "var(--warn-text)", paddingLeft: 20 }}
                            >
                              🔗 连带影响：{ce}
                            </div>
                          ))}
                        </div>
                      );
                    })}

                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6, marginTop: 2 }}>
                      <button
                        className="btn btn-sm"
                        onClick={() =>
                          setProposalDrafts((prev) => {
                            const curr = prev[msg.message_id] || [];
                            const allOn = curr.every((x) => x.enabled);
                            return {
                              ...prev,
                              [msg.message_id]: curr.map((x) => ({ ...x, enabled: !allOn })),
                            };
                          })
                        }
                      >
                        全选/反选
                      </button>
                      <button
                        className="btn btn-primary btn-sm"
                        disabled={enabledCount === 0 || busyMsgId === msg.message_id}
                        onClick={() => handleApplyPartial(msg.message_id)}
                      >
                        {busyMsgId === msg.message_id
                          ? "执行中..."
                          : `✅ 应用已选（${enabledCount}/${drafts.length} 项）`}
                      </button>
                    </div>
                  </div>
                )}
              </div>
            </div>
          );
        })}

        {sending && (
          <div className="chat-row assistant">
            <div className="chat-bubble" style={{ color: "var(--text-sub)" }}>
              ✨ AI 导演正在读取当前工程快照（rev #{project.state_revision}）并编排操作...
            </div>
          </div>
        )}
        <div ref={streamEndRef} />
      </div>

      {/* 底部输入区：机制 A 实时指代提示 + 快捷指令胶囊 + 对话输入框 */}
      <div className="copilot-footer">
        <div
          style={{
            fontSize: 10.5,
            color: "var(--text-sub)",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
          }}
        >
          <span>🎯 {deicticHint}</span>
        </div>

        <div className="chip-bar">
          {QUICK_PROMPTS.map((q) => (
            <button
              key={q.label}
              className="prompt-chip"
              disabled={sending}
              onClick={() => handleSend(q.text)}
            >
              {q.label}
            </button>
          ))}
        </div>

        <div style={{ display: "flex", gap: 6 }}>
          <textarea
            className="textarea"
            rows={2}
            style={{ resize: "none", padding: "6px 9px", fontSize: 12.5 }}
            placeholder="对 AI 导演说指令（回车发送，如：把第2段移到开头 / 在这里加画中画）..."
            value={inputText}
            onChange={(e) => setInputText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                handleSend();
              }
            }}
          />
          <button
            className="btn btn-primary"
            style={{ padding: "0 14px" }}
            disabled={sending || !inputText.trim()}
            onClick={() => handleSend()}
          >
            发送
          </button>
        </div>
      </div>

      {/* 双层记忆管理弹窗：区分「当前项目创作记忆」与「跨项目长期个人偏好」 */}
      {memoryOpen && (
        <div className="modal-backdrop" onClick={() => setMemoryOpen(false)}>
          <div className="modal-box" style={{ width: 540 }} onClick={(e) => e.stopPropagation()}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
              <h3 style={{ margin: 0 }}>🧠 AI 创作风格与偏好记忆管理</h3>
              <button className="btn btn-sm" onClick={() => setMemoryOpen(false)}>
                关闭
              </button>
            </div>

            <div style={{ display: "flex", gap: 8, marginBottom: 14 }}>
              <button
                className={`btn btn-sm ${memoryTab === "project" ? "btn-primary" : ""}`}
                onClick={() => setMemoryTab("project")}
              >
                📁 当前项目记忆（仅本草稿生效）
              </button>
              <button
                className={`btn btn-sm ${memoryTab === "global" ? "btn-primary" : ""}`}
                onClick={() => setMemoryTab("global")}
              >
                👤 长期个人偏好（跨项目通用）
              </button>
            </div>

            {memoryTab === "project" ? (
              <div style={{ display: "grid", gap: 10, fontSize: 12.5 }}>
                <div style={{ color: "var(--text-sub)", fontSize: 11.5 }}>
                  您在对话中提到的临时要求（如“不要太多转场”、“节奏快一点”）只记录在当前工程中，不会污染其他项目；也可一键升级为长期个人偏好。
                </div>

                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
                  <label>
                    <div style={{ fontSize: 11.5, color: "var(--text-sub)", marginBottom: 3 }}>本项目节奏备忘</div>
                    <input
                      className="input"
                      value={projMem.pacing_note || ""}
                      placeholder="例如：节奏紧凑明快"
                      onChange={(e) => setProjMem({ ...projMem, pacing_note: e.target.value })}
                    />
                  </label>
                  <label>
                    <div style={{ fontSize: 11.5, color: "var(--text-sub)", marginBottom: 3 }}>本项目转场约束</div>
                    <input
                      className="input"
                      value={projMem.transition_note || ""}
                      placeholder="例如：克制使用转场"
                      onChange={(e) => setProjMem({ ...projMem, transition_note: e.target.value })}
                    />
                  </label>
                </div>

                <div>
                  <div style={{ fontSize: 11.5, color: "var(--text-sub)", marginBottom: 5 }}>
                    本项目风格约束条目（{projMem.style_constraints?.length || 0}）
                  </div>
                  <div style={{ display: "grid", gap: 5, marginBottom: 7 }}>
                    {(projMem.style_constraints || []).map((rule, idx) => (
                      <div
                        key={idx}
                        style={{
                          display: "flex",
                          justifyContent: "space-between",
                          alignItems: "center",
                          background: "var(--bg-input)",
                          padding: "5px 8px",
                          borderRadius: 6,
                        }}
                      >
                        <span>• {rule}</span>
                        <div style={{ display: "flex", gap: 4 }}>
                          <button
                            className="btn btn-sm"
                            style={{ padding: "1px 6px", fontSize: 10.5 }}
                            onClick={() => handleSaveProjectMemory({ promote_to_global_rule: rule })}
                          >
                            ⬆️ 设为长期偏好
                          </button>
                          <button
                            className="btn btn-sm btn-danger"
                            style={{ padding: "1px 6px", fontSize: 10.5 }}
                            onClick={() => {
                              const next = projMem.style_constraints.filter((_, i) => i !== idx);
                              setProjMem({ ...projMem, style_constraints: next });
                              handleSaveProjectMemory({ style_constraints: next });
                            }}
                          >
                            删除
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>

                  <div style={{ display: "flex", gap: 6 }}>
                    <input
                      className="input"
                      placeholder="手动添加本项目创作约束（如：保留环境自然声，不加花哨字幕）"
                      value={newProjRule}
                      onChange={(e) => setNewProjRule(e.target.value)}
                    />
                    <button
                      className="btn btn-sm"
                      onClick={() => {
                        if (!newProjRule.trim()) return;
                        const next = [...(projMem.style_constraints || []), newProjRule.trim()];
                        setProjMem({ ...projMem, style_constraints: next });
                        setNewProjRule("");
                        handleSaveProjectMemory({ style_constraints: next });
                      }}
                    >
                      添加
                    </button>
                  </div>
                </div>

                <div style={{ display: "flex", justifyContent: "space-between", marginTop: 6 }}>
                  <button
                    className="btn btn-sm btn-danger"
                    onClick={() => handleSaveProjectMemory({ clear_chat_history: true })}
                  >
                    清空本项目对话记录
                  </button>
                  <button className="btn btn-primary btn-sm" onClick={() => handleSaveProjectMemory()}>
                    保存项目记忆
                  </button>
                </div>
              </div>
            ) : (
              <div style={{ display: "grid", gap: 10, fontSize: 12.5 }}>
                <div style={{ color: "var(--text-sub)", fontSize: 11.5 }}>
                  以下个人偏好跨所有新建项目长期生效，AI 导演在每次规划剪辑方案时都会自动参考。
                </div>

                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
                  <label>
                    <div style={{ fontSize: 11.5, color: "var(--text-sub)", marginBottom: 3 }}>长期节奏偏好</div>
                    <input
                      className="input"
                      value={userPrefs.pacing_habit}
                      onChange={(e) => setUserPrefs({ ...userPrefs, pacing_habit: e.target.value })}
                    />
                  </label>
                  <label>
                    <div style={{ fontSize: 11.5, color: "var(--text-sub)", marginBottom: 3 }}>长期转场习惯</div>
                    <input
                      className="input"
                      value={userPrefs.transition_habit}
                      onChange={(e) => setUserPrefs({ ...userPrefs, transition_habit: e.target.value })}
                    />
                  </label>
                </div>

                <div>
                  <div style={{ fontSize: 11.5, color: "var(--text-sub)", marginBottom: 5 }}>
                    个人长期剪辑准则（{userPrefs.custom_rules?.length || 0}）
                  </div>
                  <div style={{ display: "grid", gap: 5, marginBottom: 7 }}>
                    {(userPrefs.custom_rules || []).map((rule, idx) => (
                      <div
                        key={idx}
                        style={{
                          display: "flex",
                          justifyContent: "space-between",
                          alignItems: "center",
                          background: "var(--bg-input)",
                          padding: "5px 8px",
                          borderRadius: 6,
                        }}
                      >
                        <span>★ {rule}</span>
                        <button
                          className="btn btn-sm btn-danger"
                          style={{ padding: "1px 6px", fontSize: 10.5 }}
                          onClick={() => {
                            const next = userPrefs.custom_rules.filter((_, i) => i !== idx);
                            setUserPrefs({ ...userPrefs, custom_rules: next });
                            handleSaveUserPrefs({ custom_rules: next });
                          }}
                        >
                          移除
                        </button>
                      </div>
                    ))}
                  </div>

                  <div style={{ display: "flex", gap: 6 }}>
                    <input
                      className="input"
                      placeholder="新增跨项目长期个人偏好（如：背景音乐不要抢人声）"
                      value={newGlobalRule}
                      onChange={(e) => setNewGlobalRule(e.target.value)}
                    />
                    <button
                      className="btn btn-sm"
                      onClick={() => {
                        if (!newGlobalRule.trim()) return;
                        const next = [...(userPrefs.custom_rules || []), newGlobalRule.trim()];
                        setUserPrefs({ ...userPrefs, custom_rules: next });
                        setNewGlobalRule("");
                        handleSaveUserPrefs({ custom_rules: next });
                      }}
                    >
                      添加
                    </button>
                  </div>
                </div>

                <div style={{ display: "flex", justifyContent: "flex-end", marginTop: 6 }}>
                  <button className="btn btn-primary btn-sm" onClick={() => handleSaveUserPrefs()}>
                    保存长期个人偏好
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </aside>
  );
};
