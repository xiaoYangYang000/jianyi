import React, { useState } from "react";
import { api } from "../api/client";
import type { EDLProject, EditAction } from "../types/edl";

export type PackSubTab = "doodle" | "style" | "shot" | "motion" | "beat" | "audit";

interface Props {
  project: EDLProject;
  controlledSubTab?: PackSubTab;
  onProjectUpdate: (proj: EDLProject) => void;
  onApplyActions: (actions: EditAction[], instruction: string) => Promise<void>;
  notify: (msg: string) => void;
}

const DOODLE_CARDS = [
  {
    id: "marker_travel",
    name: "马克笔旅行手账",
    desc: "暖白点阵手账纸 + 橙红雪山线条渐显",
    bg: "#FAF6EE",
    ink: "#292524",
    accent: "#D95F2B",
    icon: "⛰️",
    sub: "TRAVEL SKETCH",
  },
  {
    id: "cafe_doodle",
    name: "探店美食涂鸦卡",
    desc: "奶油菜单纸 + 手绘咖啡杯与袅袅热气",
    bg: "#FCF7F0",
    ink: "#382820",
    accent: "#B45309",
    icon: "☕",
    sub: "TASTE DIARY",
  },
  {
    id: "polaroid_film",
    name: "复古胶片拍立得",
    desc: "深灰桌面 + 经典白色拍立得相框",
    bg: "#181A20",
    ink: "#F8FAFC",
    accent: "#F59E0B",
    icon: "📷",
    sub: "35MM MEMORY",
  },
  {
    id: "kraft_chapter",
    name: "极简牛皮纸章节",
    desc: "牛皮纸纹理 + 双线边框与红印章",
    bg: "#EFE5D6",
    ink: "#26211C",
    accent: "#B91C1C",
    icon: "📖",
    sub: "CHAPTER CARD",
  },
];

const STYLE_CARDS = [
  {
    id: "cinematic_teal",
    name: "电影青橙",
    desc: "暗部微青、高光微暖，大片旅拍首选",
    filter: "contrast(1.08) saturate(1.12) hue-rotate(-6deg)",
    jcut: 0.35,
  },
  {
    id: "film_warm",
    name: "胶片暖调",
    desc: "琥珀暖光柔和反差，探店日落极佳",
    filter: "sepia(0.18) contrast(1.05) saturate(1.12) brightness(1.02)",
    jcut: 0.3,
  },
  {
    id: "docu_clean",
    name: "纪实清透",
    desc: "自然克制色彩，口述纪录片首选",
    filter: "contrast(1.04) saturate(0.95) brightness(1.02)",
    jcut: 0.4,
  },
  {
    id: "vintage_fade",
    name: "复古褪色",
    desc: "低对比怀旧哑光，老街校园回忆感",
    filter: "sepia(0.28) contrast(0.92) brightness(1.04) saturate(0.85)",
    jcut: 0.25,
  },
  {
    id: "vivid_pop",
    name: "鲜艳通透",
    desc: "高饱和明快色彩，晴天美食强冲击",
    filter: "contrast(1.1) saturate(1.28)",
    jcut: 0.2,
  },
  {
    id: "none",
    name: "原片自然",
    desc: "还原手机实拍真实色彩，不叠加滤镜",
    filter: "none",
    jcut: 0.0,
  },
];

const SHOT_RECIPES = [
  {
    id: "travel_cinematic",
    name: "旅拍电影推进",
    tag: "缓推 + 叠化",
    desc: "首镜缓推定场、中景右摇、尾镜缓拉，配 0.5s 柔和叠化",
  },
  {
    id: "food_explore",
    name: "探店美食快切",
    tag: "特写缓推 + 1.2x",
    desc: "特写突出食欲、干脆硬切、中段 1.2x 紧凑节奏",
  },
  {
    id: "daily_vlog",
    name: "生活记录轻叙事",
    tag: "自然呼吸感",
    desc: "克制运镜保留真实手持感，仅首尾轻推拉 + 柔和叠化",
  },
  {
    id: "hype_montage",
    name: "高燃节奏混剪",
    tag: "强推 + 推进转场",
    desc: "全片推进感 + 丝滑推进转场 + 高潮 1.3x 提速",
  },
  {
    id: "docu_minimal",
    name: "极简纪实叙事",
    tag: "定机位 + 闪黑",
    desc: "克制构图与闪黑章节停顿，突出个人口述故事",
  },
];

const MOTION_STYLES = [
  {
    id: "cinema_reveal",
    name: "影院字距浮现",
    kicker: "TRAVEL FILM",
    accent: "#60A5FA",
    bg: "linear-gradient(135deg, #0F172A, #1E3A5F)",
  },
  {
    id: "minimal_slide",
    name: "极简上滑弹入",
    kicker: "DAILY STORY",
    accent: "#FFFFFF",
    bg: "linear-gradient(135deg, #1E293B, #334155)",
  },
  {
    id: "magazine_split",
    name: "杂志分栏角标",
    kicker: "EDITION 01",
    accent: "#F59E0B",
    bg: "linear-gradient(135deg, #27201A, #451A03)",
  },
  {
    id: "film_timecode",
    name: "复古胶片时间戳",
    kicker: "REC ● 00:00:01:12",
    accent: "#EF4444",
    bg: "linear-gradient(135deg, #18181B, #27272A)",
  },
  {
    id: "frosted_badge",
    name: "磨砂玻璃章节卡",
    kicker: "CHAPTER 01",
    accent: "#A78BFA",
    bg: "linear-gradient(135deg, #2E1065, #1E1B4B)",
  },
];

const BEAT_PRESETS = [
  { id: "travel_chill", name: "舒缓旅拍", bpm: "100 BPM", desc: "适合风景慢镜与治愈独白" },
  { id: "story_natural", name: "自然叙事", bpm: "116 BPM", desc: "适合日常 Vlog 与城市漫游" },
  { id: "vlog_upbeat", name: "动感卡点", bpm: "124 BPM", desc: "适合探店种草与轻快转场" },
  { id: "hype_fast", name: "高燃快切", bpm: "132 BPM", desc: "适合高光集锦与紧凑混剪" },
];

export const CreativePackPanel: React.FC<Props> = ({
  project,
  controlledSubTab,
  onProjectUpdate,
  onApplyActions,
  notify,
}) => {
  const [innerSubTab, setInnerSubTab] = useState<PackSubTab>("doodle");
  const subTab: PackSubTab = controlledSubTab || innerSubTab;
  const [busyId, setBusyId] = useState<string>("");

  // 手绘片头自定义输入
  const [selectedDoodle, setSelectedDoodle] = useState<string>("marker_travel");
  const [doodleTitle, setDoodleTitle] = useState<string>(project.title || "Day 1 · 出发");
  const [doodleDur, setDoodleDur] = useState<number>(2.4);

  // 动态花字自定义输入
  const [selectedMotion, setSelectedMotion] = useState<string>("cinema_reveal");
  const [motionText, setMotionText] = useState<string>(project.title || "简忆短片");

  // 调色 J-Cut 开关
  const [enableJCut, setEnableJCut] = useState<boolean>(true);

  // 连贯性体检结果
  const [auditReport, setAuditReport] = useState<{
    score: number;
    issues: Array<{ type: string; severity: string; message: string }>;
    fixActions: EditAction[];
    summary: string;
  } | null>(null);

  const previewThumb = project.assets.find((a) => a.thumb_url)?.thumb_url || "";

  const runAdapter = async (
    adapterId: string,
    busyKey: string,
    params: Record<string, unknown>,
    userIntent: string,
    autoApply = true
  ) => {
    setBusyId(busyKey);
    try {
      const res = await api.invokeAdapter(project.project_id, adapterId, {
        user_intent: userIntent,
        params,
        auto_apply: autoApply,
        base_revision: project.state_revision,
      });
      onProjectUpdate(res.edl);
      notify(res.adapter_output.summary || "已应用效果");
      return res;
    } catch (err) {
      notify(`操作失败：${(err as Error).message}`);
      return null;
    } finally {
      setBusyId("");
    }
  };

  const handleRunAudit = async () => {
    const res = await runAdapter("smart_editing.onetake", "audit", {}, "执行连贯性体检", false);
    if (!res) return;
    const diag = res.adapter_output.diagnostics || {};
    setAuditReport({
      score: Number(diag.continuity_score ?? 100),
      issues: (diag.issues as Array<{ type: string; severity: string; message: string }>) || [],
      fixActions: res.adapter_output.proposed_actions || [],
      summary: res.adapter_output.summary,
    });
  };

  return (
    <div style={{ display: "grid", gap: 10 }}>
      {/* 未由左侧父子导航直控时，显示 6 大能力胶囊切换 */}
      {!controlledSubTab && (
        <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 5 }}>
          {(
            [
              ["doodle", "🖍️ 手绘片头"],
              ["style", "🎨 画面风格"],
              ["shot", "🎥 镜头配方"],
              ["motion", "✨ 动态花字"],
              ["beat", "🥁 节奏卡点"],
              ["audit", "🛡️ 连贯体检"],
            ] as Array<[PackSubTab, string]>
          ).map(([key, label]) => (
            <button
              key={key}
              className={`btn btn-sm ${subTab === key ? "btn-primary" : ""}`}
              style={{ padding: "5px 4px", fontSize: 11.5 }}
              onClick={() => setInnerSubTab(key)}
            >
              {label}
            </button>
          ))}
        </div>
      )}

      {/* 1. 手绘趣味片头（4 套实时视觉预览自由选择） */}
      {subTab === "doodle" && (
        <div style={{ display: "grid", gap: 8 }}>
          <div style={{ fontSize: 11.5, color: "var(--text-sub)" }}>
            选择喜欢的艺术手绘风格，输入片头文案后点击生成（2 秒纯本地生成动画 MP4 并插至片头，支持一键撤销）：
          </div>

          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 7 }}>
            {DOODLE_CARDS.map((card) => {
              const active = selectedDoodle === card.id;
              return (
                <div
                  key={card.id}
                  onClick={() => setSelectedDoodle(card.id)}
                  style={{
                    borderRadius: 9,
                    overflow: "hidden",
                    cursor: "pointer",
                    border: active ? "2px solid var(--primary)" : "1px solid var(--border)",
                    background: "var(--bg-card)",
                  }}
                >
                  {/* 实时风格缩略预览区 */}
                  <div
                    style={{
                      height: 68,
                      background: card.bg,
                      color: card.ink,
                      display: "flex",
                      flexDirection: "column",
                      alignItems: "center",
                      justifyContent: "center",
                      padding: 6,
                      position: "relative",
                    }}
                  >
                    <span style={{ fontSize: 20 }}>{card.icon}</span>
                    <strong style={{ fontSize: 11, marginTop: 2, maxWidth: "100%", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {doodleTitle || project.title}
                    </strong>
                    <span style={{ width: 34, height: 2, background: card.accent, marginTop: 2 }} />
                    <span style={{ fontSize: 8.5, opacity: 0.7, marginTop: 1 }}>{card.sub}</span>
                  </div>
                  <div style={{ padding: "5px 7px" }}>
                    <div style={{ fontSize: 11.5, fontWeight: 700 }}>{card.name}</div>
                    <div style={{ fontSize: 10, color: "var(--text-sub)", marginTop: 1 }}>{card.desc}</div>
                  </div>
                </div>
              );
            })}
          </div>

          <div className="card" style={{ display: "grid", gap: 7 }}>
            <input
              className="input"
              style={{ fontSize: 12, padding: "5px 8px" }}
              placeholder="输入片头/章节标题（如：Day 1 · 抵达雪山）"
              value={doodleTitle}
              onChange={(e) => setDoodleTitle(e.target.value)}
            />
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", fontSize: 11.5 }}>
              <span>片头时长：{doodleDur.toFixed(1)}s</span>
              <input
                type="range"
                min={1.6}
                max={3.6}
                step={0.2}
                value={doodleDur}
                onChange={(e) => setDoodleDur(Number(e.target.value))}
                style={{ width: 110 }}
              />
            </div>
            <button
              className="btn btn-primary btn-sm"
              disabled={Boolean(busyId)}
              onClick={() =>
                runAdapter(
                  "art_expression.anidoodle",
                  "doodle",
                  {
                    art_style: selectedDoodle,
                    prompt_text: doodleTitle.trim() || project.title,
                    duration_sec: doodleDur,
                    insert_index: 0,
                  },
                  `生成${selectedDoodle}手绘片头`,
                  true
                )
              }
            >
              {busyId === "doodle" ? "⏳ 正在逐帧绘制片头..." : "✨ 生成所选风格并插入片头"}
            </button>
          </div>
        </div>
      )}

      {/* 2. 电影画面风格（6 套带实拍缩略图实时滤镜预览） */}
      {subTab === "style" && (
        <div style={{ display: "grid", gap: 8 }}>
          <label
            className="card"
            style={{ display: "flex", alignItems: "center", justifyContent: "space-between", fontSize: 11.5, cursor: "pointer" }}
          >
            <span>同步开启 J-Cut 声画错位（衔接更顺滑）</span>
            <input type="checkbox" checked={enableJCut} onChange={(e) => setEnableJCut(e.target.checked)} />
          </label>

          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 7 }}>
            {STYLE_CARDS.map((st) => {
              const isCurrent = (project.color_preset || "none") === st.id;
              return (
                <div
                  key={st.id}
                  onClick={() =>
                    !busyId &&
                    runAdapter(
                      "visual_style.opuscar",
                      `style_${st.id}`,
                      { style_id: st.id, enable_j_cut: enableJCut },
                      `套用${st.name}风格`,
                      true
                    )
                  }
                  style={{
                    borderRadius: 9,
                    overflow: "hidden",
                    cursor: "pointer",
                    border: isCurrent ? "2px solid var(--primary)" : "1px solid var(--border)",
                    background: "var(--bg-card)",
                  }}
                >
                  <div
                    style={{
                      height: 60,
                      background: "linear-gradient(135deg, #476A8F, #94A3B8, #1E293B)",
                      overflow: "hidden",
                      position: "relative",
                    }}
                  >
                    {previewThumb ? (
                      <img
                        src={previewThumb}
                        alt={st.name}
                        style={{ width: "100%", height: "100%", objectFit: "cover", filter: st.filter }}
                      />
                    ) : (
                      <div style={{ width: "100%", height: "100%", filter: st.filter }} />
                    )}
                    {isCurrent && (
                      <span
                        style={{
                          position: "absolute",
                          top: 4,
                          right: 4,
                          background: "var(--primary)",
                          color: "#FFF",
                          fontSize: 9.5,
                          padding: "1px 5px",
                          borderRadius: 4,
                        }}
                      >
                        当前
                      </span>
                    )}
                  </div>
                  <div style={{ padding: "5px 7px" }}>
                    <div style={{ fontSize: 11.5, fontWeight: 700 }}>{st.name}</div>
                    <div style={{ fontSize: 10, color: "var(--text-sub)", marginTop: 1 }}>{st.desc}</div>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* 3. 结构化镜头语言配方（5 套场景方案自由点选） */}
      {subTab === "shot" && (
        <div style={{ display: "grid", gap: 7 }}>
          <div style={{ fontSize: 11.5, color: "var(--text-sub)" }}>
            点击任一镜头语言配方，自动为当前主轨配置推拉摇移运镜与转场策略（锁定镜头不受影响）：
          </div>
          {SHOT_RECIPES.map((rec) => (
            <div key={rec.id} className="card" style={{ display: "grid", gap: 5 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <strong style={{ fontSize: 12 }}>{rec.name}</strong>
                <span className="badge badge-info">{rec.tag}</span>
              </div>
              <div style={{ fontSize: 11, color: "var(--text-sub)" }}>{rec.desc}</div>
              <button
                className="btn btn-sm"
                disabled={Boolean(busyId) || project.timeline.length === 0}
                onClick={() =>
                  runAdapter("shot_language.shotcraft", `shot_${rec.id}`, { recipe_name: rec.id }, `套用${rec.name}`, true)
                }
              >
                {busyId === `shot_${rec.id}` ? "应用中..." : "一键套用此镜头配方"}
              </button>
            </div>
          ))}
        </div>
      )}

      {/* 4. 动态花字特效（5 套可视化标题卡片预览与选择） */}
      {subTab === "motion" && (
        <div style={{ display: "grid", gap: 8 }}>
          <input
            className="input"
            style={{ fontSize: 12, padding: "5px 8px" }}
            placeholder="输入要展示的动态标题文案..."
            value={motionText}
            onChange={(e) => setMotionText(e.target.value)}
          />
          <div style={{ display: "grid", gap: 7 }}>
            {MOTION_STYLES.map((m) => {
              const active = selectedMotion === m.id;
              return (
                <div
                  key={m.id}
                  onClick={() => setSelectedMotion(m.id)}
                  style={{
                    borderRadius: 9,
                    overflow: "hidden",
                    cursor: "pointer",
                    border: active ? "2px solid var(--primary)" : "1px solid var(--border)",
                  }}
                >
                  <div
                    style={{
                      background: m.bg,
                      padding: "10px 12px",
                      textAlign: "center",
                      display: "flex",
                      flexDirection: "column",
                      alignItems: "center",
                      gap: 3,
                    }}
                  >
                    <span style={{ fontSize: 9, letterSpacing: 2, color: m.accent }}>{m.kicker}</span>
                    <strong style={{ fontSize: 14, color: "#FFF", letterSpacing: 2 }}>
                      {motionText || project.title}
                    </strong>
                    <span style={{ width: 48, height: 2, background: m.accent, opacity: 0.8 }} />
                  </div>
                  <div
                    style={{
                      background: "var(--bg-card)",
                      padding: "5px 9px",
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      fontSize: 11.5,
                    }}
                  >
                    <span>{m.name}</span>
                    <button
                      className="btn btn-primary btn-sm"
                      style={{ padding: "2px 8px", fontSize: 10.5 }}
                      disabled={Boolean(busyId)}
                      onClick={(e) => {
                        e.stopPropagation();
                        setSelectedMotion(m.id);
                        runAdapter(
                          "motion_effect.vibemotion",
                          `mot_${m.id}`,
                          { effect_id: m.id, text: motionText.trim() || project.title },
                          `应用${m.name}`,
                          true
                        );
                      }}
                    >
                      {busyId === `mot_${m.id}` ? "生成中..." : "应用"}
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* 5. 音乐智能卡点（4 套 BPM 方案 + 自动识别自定义 BGM） */}
      {subTab === "beat" && (
        <div style={{ display: "grid", gap: 8 }}>
          <div className="card" style={{ fontSize: 11.5, borderColor: project.bgm_url ? "var(--ok)" : "var(--border)" }}>
            {project.bgm_url ? (
              <span style={{ color: "var(--ok)" }}>✅ 已检测到自定义 BGM：点击下方任意卡点模式将优先按您的真实 BGM 鼓点吸附切点！</span>
            ) : (
              <span style={{ color: "var(--text-sub)" }}>
                💡 当前未上传 BGM：可直接点选下方 4 套黄金节奏模板卡点（或在「🎵 音频」栏上传 BGM 后按真实鼓点卡点）。
              </span>
            )}
          </div>

          {BEAT_PRESETS.map((bp) => (
            <div key={bp.id} className="card" style={{ display: "grid", gap: 5 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <strong style={{ fontSize: 12 }}>{bp.name}</strong>
                <span className="badge badge-warn">{bp.bpm}</span>
              </div>
              <div style={{ fontSize: 11, color: "var(--text-sub)" }}>{bp.desc}</div>
              <button
                className="btn btn-sm"
                disabled={Boolean(busyId) || project.timeline.length === 0}
                onClick={() =>
                  runAdapter("audio_rhythm.pdoom", `beat_${bp.id}`, { preset: bp.id }, `按${bp.name}卡点`, true)
                }
              >
                {busyId === `beat_${bp.id}` ? "分析鼓点中..." : "🥁 执行节奏卡点对齐"}
              </button>
            </div>
          ))}
        </div>
      )}

      {/* 6. 成片连贯性智能体检 */}
      {subTab === "audit" && (
        <div style={{ display: "grid", gap: 8 }}>
          <div className="card" style={{ display: "grid", gap: 7, fontSize: 11.5 }}>
            <div style={{ color: "var(--text-sub)" }}>
              自动扫描时间轴中的过长“PPT 式呆板镜头”、同源跳切、画中画字幕遮挡及未核实事实核对卡。
            </div>
            <button
              className="btn btn-primary btn-sm"
              disabled={Boolean(busyId) || project.timeline.length === 0}
              onClick={handleRunAudit}
            >
              {busyId === "audit" ? "扫描中..." : "🛡️ 开始成片连贯性体检"}
            </button>
          </div>

          {auditReport && (
            <div className="card" style={{ display: "grid", gap: 7 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <strong>体检评分</strong>
                <span className={`badge ${auditReport.score >= 85 ? "badge-ok" : "badge-warn"}`}>
                  {auditReport.score} / 100
                </span>
              </div>

              {auditReport.issues.length === 0 ? (
                <div style={{ fontSize: 11.5, color: "var(--ok)" }}>✅ 全部检测项通过，镜头节奏与多轨布局表现优秀！</div>
              ) : (
                <div style={{ display: "grid", gap: 5 }}>
                  {auditReport.issues.map((iss, idx) => (
                    <div
                      key={idx}
                      style={{
                        background: "var(--bg-input)",
                        padding: "6px 8px",
                        borderRadius: 6,
                        fontSize: 11,
                        color: "var(--warn-text)",
                      }}
                    >
                      ⚠️ {iss.message}
                    </div>
                  ))}
                  {auditReport.fixActions.length > 0 && (
                    <button
                      className="btn btn-primary btn-sm"
                      onClick={async () => {
                        await onApplyActions(auditReport.fixActions, "一键应用连贯性体检修复建议");
                        notify(`已应用 ${auditReport.fixActions.length} 项连贯性优化修复`);
                        handleRunAudit();
                      }}
                    >
                      ✅ 一键应用 {auditReport.fixActions.length} 项修复建议
                    </button>
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
};
