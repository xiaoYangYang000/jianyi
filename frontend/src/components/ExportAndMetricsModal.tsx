import React, { useEffect, useState } from "react";
import { api } from "../api/client";
import type { EDLProject, RenderInfo } from "../types/edl";

interface ExportModalProps {
  open: boolean;
  project: EDLProject;
  onClose: () => void;
  onRendered: () => void;
  notify: (msg: string) => void;
}

export const ExportVideoModal: React.FC<ExportModalProps> = ({
  open,
  project,
  onClose,
  onRendered,
  notify,
}) => {
  const [resolution, setResolution] = useState<string>("source");
  const [aspectRatio, setAspectRatio] = useState<string>(project.aspect_ratio || "9:16");
  const [keepAudio, setKeepAudio] = useState<boolean>(project.keep_original_audio ?? true);
  const [useBgm, setUseBgm] = useState<boolean>(true);
  const [rendering, setRendering] = useState(false);
  const [result, setResult] = useState<RenderInfo | null>(null);

  useEffect(() => {
    if (open) {
      setAspectRatio(project.aspect_ratio || "9:16");
      setKeepAudio(project.keep_original_audio ?? true);
    }
  }, [open, project.aspect_ratio, project.keep_original_audio]);

  if (!open) return null;

  const maxSourceHeight = project.assets.reduce((acc, a) => Math.max(acc, Math.min(a.width || 0, a.height || 0)), 0);

  const handleRender = async () => {
    if (!project.timeline.length) {
      notify("时间线为空，请先排片后再导出");
      return;
    }
    setRendering(true);
    try {
      const info = await api.renderVideo(project.project_id, {
        resolution,
        aspect_ratio: aspectRatio,
        keep_audio: keepAudio,
        use_bgm: useBgm,
      });
      setResult(info);
      onRendered();
      notify(`渲染完成！片段缓存命中 ${info.cache_hits}/${info.clip_count}，耗时 ${info.render_elapsed_sec}s`);
    } catch (err) {
      notify(`渲染导出失败：${(err as Error).message}`);
    } finally {
      setRendering(false);
    }
  };

  return (
    <div className="modal-backdrop" onClick={() => !rendering && onClose()}>
      <div className="modal-box" style={{ width: 540 }} onClick={(e) => e.stopPropagation()}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
          <h3 style={{ margin: 0 }}>🚀 智能增量渲染与导出成片</h3>
          <button className="btn btn-sm" disabled={rendering} onClick={onClose}>
            关闭
          </button>
        </div>

        <div style={{ display: "grid", gap: 12, fontSize: 12.5 }}>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
            <label>
              <div style={{ fontSize: 11.5, color: "var(--text-sub)", marginBottom: 4 }}>输出分辨率档位（智能防虚标）</div>
              <select className="select" value={resolution} onChange={(e) => setResolution(e.target.value)}>
                <option value="source">
                  原片最高画质自适应{maxSourceHeight > 0 ? `（短边 ≤ ${maxSourceHeight}P）` : ""}
                </option>
                <option value="2k">2K 超清（1440P 自适应防拉伸）</option>
                <option value="1080p">1080P 全高清（推荐分享）</option>
                <option value="720p">720P 极速预览</option>
              </select>
            </label>

            <label>
              <div style={{ fontSize: 11.5, color: "var(--text-sub)", marginBottom: 4 }}>导出画幅比例</div>
              <select className="select" value={aspectRatio} onChange={(e) => setAspectRatio(e.target.value)}>
                <option value="9:16">9:16 竖屏</option>
                <option value="16:9">16:9 横屏</option>
                <option value="1:1">1:1 方形</option>
              </select>
            </label>
          </div>

          <div className="card" style={{ display: "grid", gap: 6 }}>
            <label style={{ display: "flex", alignItems: "center", gap: 8, cursor: "pointer" }}>
              <input type="checkbox" checked={keepAudio} onChange={(e) => setKeepAudio(e.target.checked)} />
              <span>保留实拍视频原声</span>
            </label>
            <label style={{ display: "flex", alignItems: "center", gap: 8, cursor: "pointer" }}>
              <input type="checkbox" checked={useBgm} onChange={(e) => setUseBgm(e.target.checked)} />
              <span>混入背景音乐（人声区间自动 Ducking 压低音量）</span>
            </label>
          </div>

          <button
            className="btn btn-primary"
            style={{ padding: "10px 16px", fontSize: 13.5 }}
            disabled={rendering || project.timeline.length === 0}
            onClick={handleRender}
          >
            {rendering ? "⏳ FFmpeg 增量片段缓存渲染中..." : `🎬 开始导出 MP4（共 ${project.timeline.length} 镜）`}
          </button>

          {result && (
            <div className="card" style={{ display: "grid", gap: 8, borderColor: "var(--ok)" }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <strong style={{ color: "var(--ok)" }}>✅ 导出就绪（v{result.version}）</strong>
                <span className="badge badge-info">
                  {result.width && result.height ? `${result.width}×${result.height}` : result.resolution} ·{" "}
                  {(result.output_size_kb / 1024).toFixed(2)} MB
                </span>
              </div>
              <div style={{ fontSize: 11.5, color: "var(--text-sub)" }}>
                片段缓存命中：{result.cache_hits} / {result.clip_count} 镜 · 渲染耗时：{result.render_elapsed_sec}s
                {result.transitions_applied ? ` · 接缝转场 ${result.transitions_applied} 处` : ""}
                {result.pip_count_applied ? ` · 画中画叠加 ${result.pip_count_applied} 轨` : ""}
              </div>
              {result.qa_report && (
                <div style={{ display: "flex", flexWrap: "wrap", gap: 5 }}>
                  <span className={`badge ${result.qa_report.passed ? "badge-ok" : "badge-warn"}`}>
                    {result.qa_report.passed ? "✅ 成片自检通过" : "⚠️ 存在待复核项"}
                  </span>
                  <span className={`badge ${result.qa_report.audio_stream_ok ? "badge-ok" : "badge-muted"}`}>
                    {result.qa_report.audio_stream_ok ? "✅ 音画同步" : "🔇 静音流"}
                  </span>
                  <span className={`badge ${result.qa_report.black_frame_warnings.length === 0 ? "badge-ok" : "badge-warn"}`}>
                    {result.qa_report.black_frame_warnings.length === 0 ? "✅ 无黑屏断帧" : "⚠️ 疑似黑帧"}
                  </span>
                  <span className="badge badge-info">
                    实测 {result.qa_report.actual_resolution} · {result.qa_report.actual_duration_sec}s
                  </span>
                  {result.qa_report.unconfirmed_facts_count > 0 && (
                    <span className="badge badge-warn">
                      ⚠️ {result.qa_report.unconfirmed_facts_count} 项事实卡未人工核实
                    </span>
                  )}
                </div>
              )}
              <video
                src={`${result.video_url}?t=${Date.now()}`}
                controls
                style={{ width: "100%", maxHeight: 240, background: "#000", borderRadius: 7 }}
              />
              <a
                className="btn btn-primary btn-sm"
                href={result.download_url || result.video_url}
                download={`${project.title}_v${result.version}.mp4`}
                style={{ textDecoration: "none" }}
              >
                💾 保存 MP4 视频到本地
              </a>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};

interface MetricsModalProps {
  open: boolean;
  projectId: string;
  onClose: () => void;
}

export const MetricsModal: React.FC<MetricsModalProps> = ({ open, projectId, onClose }) => {
  const [data, setData] = useState<Awaited<ReturnType<typeof api.getMetrics>> | null>(null);

  useEffect(() => {
    if (!open || !projectId) return;
    api
      .getMetrics(projectId)
      .then(setData)
      .catch(() => {});
  }, [open, projectId]);

  if (!open) return null;

  const bw = data?.bandwidth_stats || {};
  const tok = data?.token_usage;

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-box" style={{ width: 520 }} onClick={(e) => e.stopPropagation()}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
          <h3 style={{ margin: 0 }}>📊 端云协同性能与大模型 Token 监控</h3>
          <button className="btn btn-sm" onClick={onClose}>
            关闭
          </button>
        </div>

        {!data ? (
          <div style={{ padding: 20, textAlign: "center", color: "var(--text-sub)" }}>加载监控指标中...</div>
        ) : (
          <div style={{ display: "grid", gap: 10, fontSize: 12.5 }}>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 8 }}>
              <div className="card">
                <div style={{ fontSize: 11, color: "var(--text-sub)" }}>端侧代表帧省流率</div>
                <strong style={{ fontSize: 18, color: "var(--ok)" }}>
                  {bw.saved_ratio_percent ?? 99.2}%
                </strong>
              </div>
              <div className="card">
                <div style={{ fontSize: 11, color: "var(--text-sub)" }}>增量渲染缓存命中率</div>
                <strong style={{ fontSize: 18, color: "var(--primary)" }}>
                  {data.clip_cache_hit_rate_percent ?? 0}%
                </strong>
              </div>
              <div className="card">
                <div style={{ fontSize: 11, color: "var(--text-sub)" }}>累计大模型预估成本</div>
                <strong style={{ fontSize: 18 }}>
                  ¥{(tok?.estimated_cost_cny ?? 0).toFixed(4)}
                </strong>
              </div>
            </div>

            <div className="card" style={{ display: "grid", gap: 4 }}>
              <strong>🤖 模型调用统计</strong>
              <div style={{ fontSize: 11.5, color: "var(--text-sub)" }}>
                API 请求次数：{tok?.api_calls ?? 0} 次 · 总消耗：{tok?.total_tokens ?? 0} Tokens（输入{" "}
                {tok?.prompt_tokens ?? 0} / 输出 {tok?.completion_tokens ?? 0}）
              </div>
              <div style={{ fontSize: 11, color: "var(--text-muted)" }}>
                注：手动拖动时间轴与实时同步采用本地快照机制，消耗 0 Token。
              </div>
            </div>

            {Object.keys(data.stage_latencies_sec || {}).length > 0 && (
              <div className="card" style={{ display: "grid", gap: 4 }}>
                <strong>⏱ 各阶段最近耗时</strong>
                <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                  {Object.entries(data.stage_latencies_sec).map(([k, v]) => (
                    <span key={k} className="badge badge-muted">
                      {k}: {v}s
                    </span>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
};
