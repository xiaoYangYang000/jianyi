import React, { useEffect, useMemo, useRef, useState } from "react";
import type { EDLProject, MediaAsset, PipClip, SubtitleItem, TimelineClip } from "../types/edl";

interface ComputedClip extends TimelineClip {
  startSec: number;
  endSec: number;
  index: number;
}

interface Props {
  project: EDLProject;
  playheadSec: number;
  isPlaying: boolean;
  selectedType: string;
  selectedId: string;
  onPlayheadChange: (sec: number) => void;
  onTogglePlay: (next?: boolean) => void;
  onSelectEntity: (
    type: "asset" | "clip" | "pip" | "subtitle" | "",
    id: string,
    manualOpNote?: string
  ) => void;
  onUpdatePip?: (
    pipId: string,
    patch: { x?: number; y?: number; scale?: number; position?: string }
  ) => void;
  onUpdateSubtitleItem?: (
    subId: string,
    patch: { x?: number; y?: number; position?: string }
  ) => void;
}

/** 独立画中画视频叠加层：支持同屏多画中画同时播放、鼠标自由拖拽定位与右下角拉角缩放 */
const PipVideoLayer: React.FC<{
  pip: PipClip;
  videoUrl: string;
  playheadSec: number;
  isPlaying: boolean;
  isSelected: boolean;
  canvasRef: React.RefObject<HTMLDivElement | null>;
  onSelect: () => void;
  onUpdatePip?: (patch: { x?: number; y?: number; scale?: number; position?: string }) => void;
}> = ({ pip, videoUrl, playheadSec, isPlaying, isSelected, canvasRef, onSelect, onUpdatePip }) => {
  const vidRef = useRef<HTMLVideoElement | null>(null);
  const loadedKeyRef = useRef<string>("");
  const headRef = useRef<number>(playheadSec);
  headRef.current = playheadSec;

  const [dragPos, setDragPos] = useState<{ x: number; y: number } | null>(null);
  const [dragScale, setDragScale] = useState<number | null>(null);

  useEffect(() => {
    const pvid = vidRef.current;
    if (!pvid || !videoUrl) return;
    const spd = Math.max(0.5, Math.min(2.0, pip.speed || 1));
    pvid.playbackRate = spd;
    pvid.muted = (pip.volume ?? 0) <= 0.01;
    const localOffset = Math.max(0, headRef.current - pip.timeline_start_sec);
    const targetTime = Math.min(pip.out_sec - 0.03, pip.in_sec + localOffset * spd);
    const key = `${pip.pip_id}|${pip.timeline_start_sec}`;

    if (!isPlaying) {
      if (!pvid.paused) pvid.pause();
      if (Math.abs((pvid.currentTime || 0) - targetTime) > 0.1) {
        try {
          pvid.currentTime = targetTime;
        } catch {
          // ignore
        }
      }
      loadedKeyRef.current = key;
      return;
    }

    if (loadedKeyRef.current !== key) {
      loadedKeyRef.current = key;
      try {
        pvid.currentTime = targetTime;
      } catch {
        // ignore
      }
    }
    if (pvid.paused) {
      pvid.play().catch(() => {});
    }
  }, [isPlaying, pip.pip_id, pip.timeline_start_sec, pip.in_sec, pip.out_sec, pip.speed, pip.volume, videoUrl]);

  useEffect(() => {
    const pvid = vidRef.current;
    if (!pvid || isPlaying) return;
    const spd = Math.max(0.5, Math.min(2.0, pip.speed || 1));
    const localOffset = Math.max(0, playheadSec - pip.timeline_start_sec);
    const targetTime = Math.min(pip.out_sec - 0.03, pip.in_sec + localOffset * spd);
    if (Math.abs((pvid.currentTime || 0) - targetTime) > 0.1) {
      try {
        pvid.currentTime = targetTime;
      } catch {
        // ignore
      }
    }
  }, [playheadSec, isPlaying, pip.timeline_start_sec, pip.in_sec, pip.out_sec, pip.speed]);

  const handleDragStart = (e: React.MouseEvent) => {
    e.stopPropagation();
    onSelect();
    if (pip.locked || !canvasRef.current || !onUpdatePip) return;
    const cRect = canvasRef.current.getBoundingClientRect();
    const boxEl = e.currentTarget as HTMLElement;
    const bRect = boxEl.getBoundingClientRect();
    const offsetX = e.clientX - bRect.left;
    const offsetY = e.clientY - bRect.top;
    let latest: { x: number; y: number } | null = null;

    const onMove = (ev: MouseEvent) => {
      const nx = Math.max(0, Math.min(0.86, (ev.clientX - cRect.left - offsetX) / cRect.width));
      const ny = Math.max(0, Math.min(0.86, (ev.clientY - cRect.top - offsetY) / cRect.height));
      latest = { x: Number(nx.toFixed(4)), y: Number(ny.toFixed(4)) };
      setDragPos(latest);
    };
    const onUp = () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
      if (latest) {
        onUpdatePip({ x: latest.x, y: latest.y, position: "custom" });
      }
      setDragPos(null);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  };

  const handleResizeStart = (e: React.MouseEvent) => {
    e.stopPropagation();
    e.preventDefault();
    onSelect();
    if (pip.locked || !canvasRef.current || !onUpdatePip) return;
    const cRect = canvasRef.current.getBoundingClientRect();
    const startX = e.clientX;
    const startScale = pip.scale || 0.34;
    let latestScale = startScale;

    const onMove = (ev: MouseEvent) => {
      const dxRatio = (ev.clientX - startX) / cRect.width;
      latestScale = Number(Math.max(0.18, Math.min(0.65, startScale + dxRatio)).toFixed(2));
      setDragScale(latestScale);
    };
    const onUp = () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
      if (Math.abs(latestScale - startScale) >= 0.02) {
        onUpdatePip({ scale: latestScale });
      }
      setDragScale(null);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  };

  const hasCustomXY = dragPos !== null || (pip.x !== undefined && pip.x !== null && pip.y !== undefined && pip.y !== null);
  const effX = dragPos ? dragPos.x : pip.x ?? 0;
  const effY = dragPos ? dragPos.y : pip.y ?? 0;
  const effScale = dragScale ?? (pip.scale || 0.34);

  const boxStyle: React.CSSProperties = {
    width: `${Math.round(effScale * 100)}%`,
    opacity: pip.opacity ?? 1,
    cursor: pip.locked ? "default" : "move",
    zIndex: 12 + (pip.z_index || 1),
    outline: isSelected ? "2px solid #FFFFFF" : "none",
    ...(hasCustomXY
      ? {
          left: `${(effX * 100).toFixed(2)}%`,
          top: `${(effY * 100).toFixed(2)}%`,
          right: "auto",
          bottom: "auto",
          transform: "none",
        }
      : {}),
  };

  return (
    <div
      className={`monitor-pip-box ${hasCustomXY ? "" : `pos-${pip.position || "top-right"}`}`}
      style={boxStyle}
      title={`画中画轨 ${(pip.track_index ?? 0) + 1}：${pip.label || pip.pip_id}（拖动自由定位，拖右下角缩放）`}
      onMouseDown={handleDragStart}
    >
      <video
        ref={vidRef}
        src={videoUrl}
        preload="auto"
        playsInline
        muted
        style={{ pointerEvents: "none" }}
        onLoadedMetadata={() => {
          if (vidRef.current) {
            const offset = Math.max(0, headRef.current - pip.timeline_start_sec);
            vidRef.current.currentTime = Math.min(
              pip.out_sec - 0.03,
              pip.in_sec + offset * (pip.speed || 1)
            );
            if (isPlaying) vidRef.current.play().catch(() => {});
          }
        }}
      />
      {!pip.locked && (
        <div
          onMouseDown={handleResizeStart}
          title="拖拽缩放画中画大小"
          style={{
            position: "absolute",
            right: 0,
            bottom: 0,
            width: 14,
            height: 14,
            background: "rgba(139, 92, 246, 0.9)",
            borderTopLeftRadius: 5,
            cursor: "nwse-resize",
            zIndex: 4,
          }}
        />
      )}
    </div>
  );
};

const COLOR_PRESET_CSS: Record<string, string> = {
  cinematic_teal: "contrast(1.08) saturate(1.12) hue-rotate(-6deg)",
  film_warm: "sepia(0.18) contrast(1.05) saturate(1.12) brightness(1.02)",
  docu_clean: "contrast(1.04) saturate(0.95) brightness(1.02)",
  vintage_fade: "sepia(0.28) contrast(0.92) brightness(1.04) saturate(0.85)",
  vivid_pop: "contrast(1.1) saturate(1.28)",
};

function formatClock(sec: number): string {
  const safe = Math.max(0, Number.isFinite(sec) ? sec : 0);
  const mins = Math.floor(safe / 60);
  const secs = Math.floor(safe % 60);
  const tenths = Math.floor((safe - Math.floor(safe)) * 10);
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}.${tenths}`;
}

export const StudioPlayer: React.FC<Props> = ({
  project,
  playheadSec,
  isPlaying,
  selectedType,
  selectedId,
  onPlayheadChange,
  onTogglePlay,
  onSelectEntity,
  onUpdatePip,
  onUpdateSubtitleItem,
}) => {
  const mainVideoRef = useRef<HTMLVideoElement | null>(null);
  const canvasRef = useRef<HTMLDivElement | null>(null);
  const playheadRef = useRef<number>(playheadSec);
  playheadRef.current = playheadSec;

  // 记录上一次已经定位好的 clip_id，播放期间只在真正切换片段时才 seek，绝不打断 4K 硬件解码器
  const loadedClipKeyRef = useRef<string>("");
  const lastUiPushRef = useRef<number>(0);

  const [previewRawAsset, setPreviewRawAsset] = useState(false);

  const selectedAsset: MediaAsset | undefined = useMemo(() => {
    if (selectedType !== "asset") return undefined;
    return project.assets.find((a) => a.asset_id === selectedId);
  }, [project.assets, selectedType, selectedId]);

  useEffect(() => {
    if (selectedType === "asset" && !isPlaying && project.timeline.length === 0) {
      setPreviewRawAsset(true);
    } else if (selectedType !== "asset" || isPlaying) {
      setPreviewRawAsset(false);
    }
  }, [selectedType, selectedId, isPlaying, project.timeline.length]);

  const computedClips: ComputedClip[] = useMemo(() => {
    let acc = 0;
    return (project.timeline || []).map((c, idx) => {
      const dur = Math.max(0.2, c.effective_duration || (c.out_sec - c.in_sec) / Math.max(0.5, c.speed || 1));
      const item: ComputedClip = {
        ...c,
        startSec: acc,
        endSec: acc + dur,
        effective_duration: dur,
        index: idx,
      };
      acc += dur;
      return item;
    });
  }, [project.timeline]);

  const totalDuration = useMemo(() => {
    if (!computedClips.length) return 0;
    return computedClips[computedClips.length - 1].endSec;
  }, [computedClips]);

  const activeClip: ComputedClip | undefined = useMemo(() => {
    if (!computedClips.length) return undefined;
    const found = computedClips.find((c) => playheadSec >= c.startSec && playheadSec < c.endSec);
    return found || computedClips[computedClips.length - 1];
  }, [computedClips, playheadSec]);

  const nextClip: ComputedClip | undefined = useMemo(() => {
    if (!activeClip) return undefined;
    return computedClips[activeClip.index + 1];
  }, [computedClips, activeClip]);

  const activeClipAsset = useMemo(() => {
    if (!activeClip) return undefined;
    return project.assets.find((a) => a.asset_id === activeClip.asset_id);
  }, [project.assets, activeClip]);

  const nextClipUrl = useMemo(() => {
    if (!nextClip) return "";
    const a = project.assets.find((x) => x.asset_id === nextClip.asset_id);
    return nextClip.video_url || a?.video_url || "";
  }, [nextClip, project.assets]);

  const activePips: PipClip[] = useMemo(() => {
    if (!project.pip_clips?.length) return [];
    return project.pip_clips
      .filter((p) => {
        const endS = p.timeline_end_sec ?? p.timeline_start_sec + p.effective_duration;
        return playheadSec >= p.timeline_start_sec && playheadSec < endS;
      })
      .sort((a, b) => (a.z_index ?? 1) - (b.z_index ?? 1) || (a.track_index ?? 0) - (b.track_index ?? 0));
  }, [project.pip_clips, playheadSec]);

  const activeSubItems: SubtitleItem[] = useMemo(() => {
    if (!project.subtitles?.length) return [];
    return project.subtitles.filter((s) => s.text && playheadSec >= s.start_sec && playheadSec < s.end_sec);
  }, [project.subtitles, playheadSec]);

  const [draggingSub, setDraggingSub] = useState<{ id: string; x: number; y: number } | null>(null);

  const handleDragSubItem = (sub: SubtitleItem, e: React.MouseEvent) => {
    e.stopPropagation();
    onSelectEntity("subtitle", sub.sub_id, `在监视器选中独立字幕 ${sub.sub_id}`);
    if (sub.locked || !canvasRef.current || !onUpdateSubtitleItem) return;
    const cRect = canvasRef.current.getBoundingClientRect();
    let latest: { x: number; y: number } | null = null;
    const onMove = (ev: MouseEvent) => {
      const nx = Number(Math.max(0.1, Math.min(0.9, (ev.clientX - cRect.left) / cRect.width)).toFixed(4));
      const ny = Number(Math.max(0.06, Math.min(0.94, (ev.clientY - cRect.top) / cRect.height)).toFixed(4));
      latest = { x: nx, y: ny };
      setDraggingSub({ id: sub.sub_id, x: nx, y: ny });
    };
    const onUp = () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
      if (latest) {
        onUpdateSubtitleItem(sub.sub_id, { x: latest.x, y: latest.y, position: "custom" });
      }
      setDraggingSub(null);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  };

  const mainVideoUrl =
    previewRawAsset && selectedAsset
      ? selectedAsset.video_url
      : activeClip?.video_url || activeClipAsset?.video_url || "";

  // 切换片段或暂停拖动时精确定位；播放状态下交由硬件 <video> 自身流畅解码，不再每帧强行 seek 打架
  useEffect(() => {
    const vid = mainVideoRef.current;
    if (!vid || !mainVideoUrl || previewRawAsset || !activeClip) return;

    const spd = Math.max(0.5, Math.min(2.0, activeClip.speed || 1));
    vid.playbackRate = spd;
    vid.muted = !(project.keep_original_audio ?? true);

    const clipKey = `${activeClip.clip_id}|${activeClip.in_sec}|${activeClip.out_sec}`;
    const localOffset = Math.max(0, playheadRef.current - activeClip.startSec);
    const targetMediaTime = Math.min(activeClip.out_sec - 0.03, activeClip.in_sec + localOffset * spd);

    if (!isPlaying) {
      if (!vid.paused) vid.pause();
      if (Math.abs((vid.currentTime || 0) - targetMediaTime) > 0.08) {
        try {
          vid.currentTime = targetMediaTime;
        } catch {
          // ignore until loadedmetadata
        }
      }
      loadedClipKeyRef.current = clipKey;
      return;
    }

    // 播放中：仅当真正切到新镜头时定位一次起始点，随后让硬件解码器全速丝滑运行
    if (loadedClipKeyRef.current !== clipKey) {
      loadedClipKeyRef.current = clipKey;
      try {
        vid.currentTime = targetMediaTime;
      } catch {
        // ignore
      }
    }
    if (vid.paused) {
      vid.play().catch(() => {});
    }
  }, [activeClip?.clip_id, activeClip?.in_sec, activeClip?.out_sec, activeClip?.speed, isPlaying, mainVideoUrl, previewRawAsset, project.keep_original_audio]);

  // 暂停状态下用户拖动时间轴红线时同步静态帧
  useEffect(() => {
    const vid = mainVideoRef.current;
    if (!vid || isPlaying || previewRawAsset || !activeClip) return;
    const spd = Math.max(0.5, Math.min(2.0, activeClip.speed || 1));
    const localOffset = Math.max(0, playheadSec - activeClip.startSec);
    const targetMediaTime = Math.min(activeClip.out_sec - 0.03, activeClip.in_sec + localOffset * spd);
    if (Math.abs((vid.currentTime || 0) - targetMediaTime) > 0.08) {
      try {
        vid.currentTime = targetMediaTime;
      } catch {
        // ignore
      }
    }
  }, [playheadSec, isPlaying, previewRawAsset, activeClip]);

  // 硬件时钟主循环：直接读取 <video>.currentTime 推进播放头（并将 React 状态更新节流至 ~15Hz，消除 60Hz 全树重渲染卡顿）
  useEffect(() => {
    if (!isPlaying || previewRawAsset || !activeClip) return;
    if (totalDuration <= 0) {
      onTogglePlay(false);
      return;
    }

    let rafId = 0;
    let lastFallbackTs = performance.now();

    const tick = (now: number) => {
      const vid = mainVideoRef.current;
      const spd = Math.max(0.5, Math.min(2.0, activeClip.speed || 1));
      let computedHead = playheadRef.current;

      if (vid && !vid.paused && vid.readyState >= 2) {
        const mediaPos = vid.currentTime;
        const clipElapsed = Math.max(0, (mediaPos - activeClip.in_sec) / spd);
        computedHead = activeClip.startSec + clipElapsed;
        lastFallbackTs = now;
      } else {
        // 缓冲瞬间平滑兜底，避免时间轴卡死
        const dt = Math.min(0.05, Math.max(0, (now - lastFallbackTs) / 1000));
        lastFallbackTs = now;
        computedHead = playheadRef.current + dt;
      }

      if (computedHead >= totalDuration - 0.03) {
        onPlayheadChange(Number(totalDuration.toFixed(2)));
        onTogglePlay(false);
        return;
      }

      // 切镜瞬间立即同步，其余时刻节流 65ms (~15Hz) 更新 UI 播放头，画面保持原生 60fps 硬件流畅
      const crossedBoundary = computedHead >= activeClip.endSec - 0.02;
      if (crossedBoundary || now - lastUiPushRef.current >= 65) {
        lastUiPushRef.current = now;
        onPlayheadChange(crossedBoundary ? Number((activeClip.endSec + 0.01).toFixed(2)) : Number(computedHead.toFixed(2)));
      }
      rafId = requestAnimationFrame(tick);
    };

    rafId = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(rafId);
  }, [isPlaying, previewRawAsset, activeClip, totalDuration, onPlayheadChange, onTogglePlay]);

  // 0 秒实时 CSS 转场效果模拟
  const transitionStyle = useMemo((): {
    videoStyle: React.CSSProperties;
    blackOverlayOpacity: number;
    badgeText: string;
  } => {
    if (!activeClip || previewRawAsset) {
      return { videoStyle: {}, blackOverlayOpacity: 0, badgeText: "" };
    }
    const trans = activeClip.transition || "cut";
    const tDur = Math.max(0.25, activeClip.transition_duration || 0.45);
    const remain = activeClip.endSec - playheadSec;

    const prevClip = activeClip.index > 0 ? computedClips[activeClip.index - 1] : undefined;
    const prevTrans = prevClip?.transition || "cut";
    const prevDur = Math.max(0.25, prevClip?.transition_duration || 0.45);
    const elapsedInCurr = playheadSec - activeClip.startSec;

    if (trans !== "cut" && trans !== "none" && remain <= tDur / 2 && activeClip.index < computedClips.length - 1) {
      const progress = Math.max(0, Math.min(1, (tDur / 2 - remain) / (tDur / 2)));
      if (trans === "fade") {
        return { videoStyle: { opacity: 1 - progress * 0.65 }, blackOverlayOpacity: 0, badgeText: "◐ 叠化转场" };
      }
      if (trans === "fadeblack") {
        return { videoStyle: {}, blackOverlayOpacity: progress * 0.92, badgeText: "■ 闪黑转场" };
      }
      if (trans === "slide") {
        return { videoStyle: { transform: `translateX(-${Math.round(progress * 18)}%)` }, blackOverlayOpacity: 0, badgeText: "◧ 推进转场" };
      }
    }

    if (prevTrans !== "cut" && prevTrans !== "none" && elapsedInCurr <= prevDur / 2) {
      const progress = Math.max(0, Math.min(1, 1 - elapsedInCurr / (prevDur / 2)));
      if (prevTrans === "fade") {
        return { videoStyle: { opacity: 1 - progress * 0.65 }, blackOverlayOpacity: 0, badgeText: "◐ 叠化转场" };
      }
      if (prevTrans === "fadeblack") {
        return { videoStyle: {}, blackOverlayOpacity: progress * 0.92, badgeText: "■ 闪黑转场" };
      }
      if (prevTrans === "slide") {
        return { videoStyle: { transform: `translateX(${Math.round(progress * 18)}%)` }, blackOverlayOpacity: 0, badgeText: "◧ 推进转场" };
      }
    }

    return { videoStyle: {}, blackOverlayOpacity: 0, badgeText: "" };
  }, [activeClip, computedClips, playheadSec, previewRawAsset]);

  const ratioClass =
    project.aspect_ratio === "9:16"
      ? "ratio-9-16"
      : project.aspect_ratio === "1:1"
      ? "ratio-1-1"
      : "ratio-16-9";

  const handleClickPlay = () => {
    if (previewRawAsset && project.timeline.length > 0) {
      setPreviewRawAsset(false);
    }
    if (!isPlaying && totalDuration > 0 && playheadSec >= totalDuration - 0.08) {
      loadedClipKeyRef.current = "";
      onPlayheadChange(0);
    }
    onTogglePlay(!isPlaying);
  };

  const activeColorPreset = !previewRawAsset
    ? activeClip?.color_preset || project.color_preset || "none"
    : "none";
  const colorFilterCss = COLOR_PRESET_CSS[activeColorPreset] || undefined;

  return (
    <section className="monitor-panel">
      {/* 隐藏预加载通道：提前缓冲下一段镜头，消除 4K 切镜卡顿 */}
      {nextClipUrl && nextClipUrl !== mainVideoUrl && (
        <video src={nextClipUrl} preload="auto" muted playsInline style={{ display: "none" }} />
      )}

      <div className="monitor-stage-wrap">
        <div ref={canvasRef} className={`monitor-canvas ${ratioClass}`}>
          {mainVideoUrl ? (
            <video
              ref={mainVideoRef}
              className="monitor-main-video"
              src={mainVideoUrl}
              preload="auto"
              style={{
                ...transitionStyle.videoStyle,
                ...(colorFilterCss ? { filter: colorFilterCss } : {}),
              }}
              playsInline
              controls={previewRawAsset}
              onLoadedMetadata={() => {
                if (!previewRawAsset && activeClip && mainVideoRef.current) {
                  const offset = Math.max(0, playheadRef.current - activeClip.startSec);
                  mainVideoRef.current.currentTime = Math.min(
                    activeClip.out_sec - 0.03,
                    activeClip.in_sec + offset * (activeClip.speed || 1)
                  );
                  if (isPlaying) {
                    mainVideoRef.current.play().catch(() => {});
                  }
                }
              }}
            />
          ) : (
            <div style={{ textAlign: "center", padding: 24, color: "#94A3B8", fontSize: 12.5, lineHeight: 1.7 }}>
              <div style={{ fontSize: 26, marginBottom: 6 }}>🎬</div>
              <div>导入素材后，在右侧对 AI 导演说一句话（如：“帮我剪一条节奏紧凑的短片”）</div>
              <div style={{ fontSize: 11.5, color: "#64748B" }}>或直接从左侧素材库点击「＋主轨」手动排片，此处支持 0 秒实时预览</div>
            </div>
          )}

          {transitionStyle.blackOverlayOpacity > 0 && (
            <div
              style={{
                position: "absolute",
                inset: 0,
                background: "#000",
                opacity: transitionStyle.blackOverlayOpacity,
                pointerEvents: "none",
                zIndex: 11,
              }}
            />
          )}

          {!previewRawAsset &&
            activePips.map((pip) => {
              const pAsset = project.assets.find((a) => a.asset_id === pip.asset_id);
              const pUrl = pip.video_url || pAsset?.video_url || "";
              if (!pUrl) return null;
              return (
                <PipVideoLayer
                  key={pip.pip_id}
                  pip={pip}
                  videoUrl={pUrl}
                  playheadSec={playheadSec}
                  isPlaying={isPlaying}
                  isSelected={selectedType === "pip" && selectedId === pip.pip_id}
                  canvasRef={canvasRef}
                  onSelect={() =>
                    onSelectEntity("pip", pip.pip_id, `在监视器选中了画中画 ${pip.pip_id}`)
                  }
                  onUpdatePip={onUpdatePip ? (patch) => onUpdatePip(pip.pip_id, patch) : undefined}
                />
              );
            })}

          {!previewRawAsset && computedClips.length > 0 && (
            <div className="monitor-badge-ai">
              {project.ai_disclosure_text || "AI 辅助粗剪 · 实拍原素材"}
            </div>
          )}

          {transitionStyle.badgeText && (
            <div
              style={{
                position: "absolute",
                top: 8,
                left: 8,
                zIndex: 15,
                background: "rgba(37, 99, 235, 0.85)",
                color: "#FFF",
                fontSize: 10.5,
                padding: "2px 8px",
                borderRadius: 5,
              }}
            >
              {transitionStyle.badgeText}
            </div>
          )}

          {!previewRawAsset &&
            activeClip?.title_overlay &&
            playheadSec - activeClip.startSec <= Math.min(2.6, activeClip.effective_duration) && (
              <div className="monitor-title-overlay">{activeClip.title_overlay}</div>
            )}

          {/* 独立可叠加多字幕轨实时渲染（支持跨镜头与监视器内自由拖拽定位） */}
          {!previewRawAsset &&
            (project.subtitle_style?.visible ?? true) &&
            activeSubItems.map((sub) => {
              const gStyle = project.subtitle_style || {
                preset: "clean_outline",
                font_size: "medium",
                position: "bottom",
                visible: true,
              };
              const preset = sub.style_preset || gStyle.preset || "clean_outline";
              const sizeKey = sub.font_size || gStyle.font_size || "medium";
              const fs = sizeKey === "small" ? 11 : sizeKey === "large" ? 15 : 12.5;
              const isDrag = draggingSub?.id === sub.sub_id;
              const hasXY = isDrag || (sub.x !== undefined && sub.x !== null && sub.y !== undefined && sub.y !== null);
              const ex = isDrag ? draggingSub!.x : sub.x ?? 0.5;
              const ey = isDrag ? draggingSub!.y : sub.y ?? 0.85;
              const isSel = selectedType === "subtitle" && selectedId === sub.sub_id;

              const posStyle: React.CSSProperties = hasXY
                ? { left: `${ex * 100}%`, top: `${ey * 100}%`, bottom: "auto", transform: "translate(-50%, -50%)" }
                : sub.position === "top"
                ? { top: "10%", bottom: "auto", left: "50%", transform: "translateX(-50%)" }
                : sub.position === "center"
                ? { top: "50%", bottom: "auto", left: "50%", transform: "translate(-50%, -50%)" }
                : { bottom: gStyle.position === "raised" ? "14%" : "12px", left: "50%", transform: "translateX(-50%)" };

              const lookStyle: React.CSSProperties =
                preset === "motion_badge"
                  ? {
                      background: "linear-gradient(135deg, rgba(10,18,36,0.84), rgba(20,38,72,0.82))",
                      border: "1.5px solid rgba(96, 165, 250, 0.85)",
                      borderTop: "3px solid #FACC15",
                      borderRadius: "10px",
                      padding: "6px 16px",
                      color: "#FFFFFF",
                      fontWeight: 700,
                      letterSpacing: "1.8px",
                      boxShadow: "0 6px 22px rgba(15, 23, 42, 0.55)",
                      textShadow: "0 2px 6px rgba(0,0,0,0.7)",
                    }
                  : preset === "dark_pill"
                  ? {}
                  : preset === "warm_film"
                  ? {
                      background: "transparent",
                      color: "#FDE082",
                      textShadow: "-1px -1px 0 #18120C, 1px 1px 0 #18120C, 0 2px 6px rgba(0,0,0,0.8)",
                    }
                  : preset === "cinema_thin"
                  ? {
                      background: "transparent",
                      fontWeight: 500,
                      letterSpacing: "2.5px",
                      textShadow: "0 2px 8px rgba(0,0,0,0.92)",
                    }
                  : {
                      background: "transparent",
                      color: "#FFFFFF",
                      textShadow:
                        "-1.2px -1.2px 0 #0F172A, 1.2px -1.2px 0 #0F172A, -1.2px 1.2px 0 #0F172A, 1.2px 1.2px 0 #0F172A",
                    };

              return (
                <div
                  key={sub.sub_id}
                  className="monitor-sub-overlay"
                  style={{
                    ...posStyle,
                    ...lookStyle,
                    fontSize: preset === "cinema_thin" ? fs - 1 : fs,
                    pointerEvents: "auto",
                    cursor: sub.locked ? "default" : "move",
                    zIndex: 18 + (sub.track_index ?? 0),
                    outline: isSel ? "1.5px dashed #60A5FA" : "none",
                  }}
                  title="按住拖动可自由摆放该层字幕位置"
                  onMouseDown={(e) => handleDragSubItem(sub, e)}
                >
                  {sub.text}
                </div>
              );
            })}

          {!previewRawAsset &&
            activeClip?.subtitle_text &&
            (project.subtitle_style?.visible ?? true) && (() => {
              const ss = project.subtitle_style || {
                preset: "clean_outline",
                font_size: "medium",
                position: "bottom",
                visible: true,
              };
              const fs =
                ss.font_size === "small" ? 11 : ss.font_size === "large" ? 15 : 12.5;
              const bottomPx = ss.position === "raised" ? "14%" : "12px";
              const preset = ss.preset || "clean_outline";
              const baseStyle: React.CSSProperties = {
                bottom: bottomPx,
                fontSize: preset === "cinema_thin" ? fs - 1 : fs,
                letterSpacing: preset === "cinema_thin" ? "2.5px" : "0.3px",
              };
              if (preset === "dark_pill") {
                return (
                  <div className="monitor-sub-overlay" style={baseStyle}>
                    {activeClip.subtitle_text}
                  </div>
                );
              }
              if (preset === "warm_film") {
                return (
                  <div
                    className="monitor-sub-overlay"
                    style={{
                      ...baseStyle,
                      background: "transparent",
                      color: "#FDE082",
                      textShadow:
                        "-1px -1px 0 #18120C, 1px -1px 0 #18120C, -1px 1px 0 #18120C, 1px 1px 0 #18120C, 0 2px 6px rgba(0,0,0,0.8)",
                    }}
                  >
                    {activeClip.subtitle_text}
                  </div>
                );
              }
              if (preset === "cinema_thin") {
                return (
                  <div
                    className="monitor-sub-overlay"
                    style={{
                      ...baseStyle,
                      background: "transparent",
                      fontWeight: 500,
                      color: "#F8FAFC",
                      textShadow: "0 2px 8px rgba(0,0,0,0.92), 0 0 2px rgba(0,0,0,0.85)",
                    }}
                  >
                    {activeClip.subtitle_text}
                  </div>
                );
              }
              return (
                <div
                  className="monitor-sub-overlay"
                  style={{
                    ...baseStyle,
                    background: "transparent",
                    color: "#FFFFFF",
                    textShadow:
                      "-1.2px -1.2px 0 #0F172A, 1.2px -1.2px 0 #0F172A, -1.2px 1.2px 0 #0F172A, 1.2px 1.2px 0 #0F172A, 0 2px 6px rgba(0,0,0,0.75)",
                  }}
                >
                  {activeClip.subtitle_text}
                </div>
              );
            })()}
        </div>
      </div>

      <div className="monitor-bar">
        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
          <button
            className="btn btn-sm"
            disabled={computedClips.length === 0}
            onClick={() => {
              onTogglePlay(false);
              loadedClipKeyRef.current = "";
              onPlayheadChange(0);
            }}
            title="回到片头 00:00"
          >
            ⏮
          </button>
          <button
            className="btn btn-primary btn-sm"
            disabled={computedClips.length === 0}
            onClick={handleClickPlay}
            style={{ minWidth: 72 }}
          >
            {isPlaying ? "⏸ 暂停" : "▶ 播放"}
          </button>
          <span style={{ fontFamily: "Consolas, monospace", fontSize: 12.5, marginLeft: 4 }}>
            <strong>{formatClock(playheadSec)}</strong>
            <span style={{ color: "var(--text-muted)" }}> / {formatClock(totalDuration)}</span>
          </span>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 11.5, color: "var(--text-sub)" }}>
          {previewRawAsset && selectedAsset ? (
            <>
              <span>源素材预览：{selectedAsset.filename}</span>
              {computedClips.length > 0 && (
                <button className="btn btn-sm" onClick={() => setPreviewRawAsset(false)}>
                  返回时间线合成预览
                </button>
              )}
            </>
          ) : activeClip ? (
            <span>
              当前：第 {activeClip.index + 1}/{computedClips.length} 镜（{activeClip.clip_id} · {activeClip.speed}x）
              {activePips.length > 0 ? ` + 🖼️ 画中画×${activePips.length}` : ""}
            </span>
          ) : (
            <span>就绪 · {project.aspect_ratio} 画布</span>
          )}

          {selectedAsset && !previewRawAsset && (
            <button className="btn btn-sm" onClick={() => setPreviewRawAsset(true)}>
              预览选中源素材
            </button>
          )}
        </div>
      </div>
    </section>
  );
};
