import React, { useMemo, useRef, useState } from "react";
import type { EDLProject, EditAction, PipClip, SubtitleItem, TimelineClip } from "../types/edl";

interface ComputedClip extends TimelineClip {
  startSec: number;
  endSec: number;
  index: number;
}

interface Props {
  project: EDLProject;
  playheadSec: number;
  selectedType: string;
  selectedId: string;
  onPlayheadChange: (sec: number, syncNote?: string) => void;
  onSelectEntity: (
    type: "asset" | "clip" | "pip" | "subtitle" | "",
    id: string,
    manualOpNote?: string
  ) => void;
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

const TRANSITION_META: Record<string, { icon: string; label: string }> = {
  cut: { icon: "◇", label: "无转场（硬切）" },
  none: { icon: "◇", label: "无转场（硬切）" },
  fade: { icon: "◐", label: "柔和叠化" },
  fadeblack: { icon: "■", label: "闪黑过渡" },
  slide: { icon: "◧", label: "丝滑推进" },
};

export const MultiTrackTimeline: React.FC<Props> = ({
  project,
  playheadSec,
  selectedType,
  selectedId,
  onPlayheadChange,
  onSelectEntity,
  onApplyActions,
  notify,
}) => {
  const [pxPerSec, setPxPerSec] = useState<number>(64);
  const scrollAreaRef = useRef<HTMLDivElement | null>(null);

  // 转场悬浮点选气泡状态
  const [transPopover, setTransPopover] = useState<{
    clipId: string;
    currentType: string;
    currentDur: number;
    x: number;
    y: number;
  } | null>(null);
  const [applyAllSeams, setApplyAllSeams] = useState(false);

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

  const stageWidthPx = Math.max(760, Math.ceil((totalDuration + 4) * pxPerSec));

  const selectedClip = useMemo(() => {
    if (selectedType === "clip") {
      return computedClips.find((c) => c.clip_id === selectedId);
    }
    return computedClips.find((c) => playheadSec >= c.startSec && playheadSec < c.endSec) || computedClips[0];
  }, [computedClips, selectedType, selectedId, playheadSec]);

  const selectedPip: PipClip | undefined = useMemo(() => {
    if (selectedType !== "pip") return undefined;
    return (project.pip_clips || []).find((p) => p.pip_id === selectedId);
  }, [project.pip_clips, selectedType, selectedId]);

  const selectedSubItem: SubtitleItem | undefined = useMemo(() => {
    if (selectedType !== "subtitle") return undefined;
    return (project.subtitles || []).find((s) => s.sub_id === selectedId);
  }, [project.subtitles, selectedType, selectedId]);

  const pipLaneCount = useMemo(() => {
    if (!project.pip_clips?.length) return 1;
    return Math.max(1, ...project.pip_clips.map((p) => (p.track_index ?? 0) + 1));
  }, [project.pip_clips]);

  const pipLanes = useMemo(
    () => Array.from({ length: pipLaneCount }, (_, idx) => pipLaneCount - 1 - idx),
    [pipLaneCount]
  );

  const subLaneCount = useMemo(() => {
    if (!project.subtitles?.length) return 1;
    return Math.max(1, ...project.subtitles.map((s) => (s.track_index ?? 0) + 1));
  }, [project.subtitles]);

  const subLanes = useMemo(
    () => Array.from({ length: subLaneCount }, (_, idx) => idx),
    [subLaneCount]
  );
  const seekFromClientX = (clientX: number, commitNote = false) => {
    const area = scrollAreaRef.current;
    if (!area) return;
    const rect = area.getBoundingClientRect();
    const offsetX = clientX - rect.left + area.scrollLeft;
    const sec = Math.max(0, Math.min(Math.max(totalDuration, 0), offsetX / pxPerSec));
    onPlayheadChange(Number(sec.toFixed(2)), commitNote ? `移动播放头至 ${sec.toFixed(1)}s` : undefined);
  };

  const handleRulerMouseDown = (e: React.MouseEvent) => {
    e.preventDefault();
    seekFromClientX(e.clientX, false);
    const onMove = (ev: MouseEvent) => seekFromClientX(ev.clientX, false);
    const onUp = (ev: MouseEvent) => {
      seekFromClientX(ev.clientX, true);
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  };

  // 左右把手拖拽裁剪镜头时长
  const handleTrimDrag = (clip: ComputedClip, side: "left" | "right", e: React.MouseEvent) => {
    e.stopPropagation();
    e.preventDefault();
    if (clip.locked) {
      notify(`镜头 ${clip.clip_id} 已锁定，请先解锁后再裁剪`);
      return;
    }
    const asset = project.assets.find((a) => a.asset_id === clip.asset_id);
    const maxAssetDur = asset ? asset.duration_sec : clip.out_sec + 5;
    const startX = e.clientX;

    const onUp = async (ev: MouseEvent) => {
      window.removeEventListener("mouseup", onUp);
      const deltaSec = ((ev.clientX - startX) / pxPerSec) * (clip.speed || 1);
      if (Math.abs(deltaSec) < 0.12) return;

      let nextIn = clip.in_sec;
      let nextOut = clip.out_sec;
      if (side === "left") {
        nextIn = Math.max(0, Math.min(clip.out_sec - 0.5, Number((clip.in_sec + deltaSec).toFixed(2))));
      } else {
        nextOut = Math.min(maxAssetDur, Math.max(clip.in_sec + 0.5, Number((clip.out_sec + deltaSec).toFixed(2))));
      }
      await onApplyActions(
        [
          makeAction("trim_clip", `拖拽裁剪镜头 ${clip.clip_id} 为 [${nextIn}s, ${nextOut}s]`, {
            clip_id: clip.clip_id,
            in_sec: nextIn,
            out_sec: nextOut,
          }),
        ],
        `手动裁剪 ${clip.clip_id}`
      );
    };

    window.addEventListener("mouseup", onUp);
  };

  // 画中画色块水平拖拽调整出现时刻
  const handlePipDrag = (pip: PipClip, e: React.MouseEvent) => {
    if (pip.locked) return;
    const startX = e.clientX;
    const origStart = pip.timeline_start_sec;
    const onUp = async (ev: MouseEvent) => {
      window.removeEventListener("mouseup", onUp);
      const deltaSec = (ev.clientX - startX) / pxPerSec;
      if (Math.abs(deltaSec) < 0.15) return;
      const nextStart = Math.max(
        0,
        Math.min(Math.max(0, totalDuration - 0.5), Number((origStart + deltaSec).toFixed(2)))
      );
      await onApplyActions(
        [
          makeAction("update_pip", `移动画中画 ${pip.pip_id} 到 ${nextStart}s`, {
            pip_id: pip.pip_id,
            timeline_start_sec: nextStart,
          }),
        ],
        `拖动调整画中画 ${pip.pip_id} 位置`
      );
    };
    window.addEventListener("mouseup", onUp);
  };

  // 独立字幕块水平拖拽调整出现区间
  const handleSubItemDrag = (sub: SubtitleItem, e: React.MouseEvent) => {
    if (sub.locked) return;
    const startX = e.clientX;
    const origStart = sub.start_sec;
    const span = Math.max(0.4, sub.end_sec - sub.start_sec);
    const onUp = async (ev: MouseEvent) => {
      window.removeEventListener("mouseup", onUp);
      const deltaSec = (ev.clientX - startX) / pxPerSec;
      if (Math.abs(deltaSec) < 0.15) return;
      const nextStart = Math.max(0, Math.min(Math.max(0, totalDuration - 0.4), Number((origStart + deltaSec).toFixed(2))));
      await onApplyActions(
        [
          makeAction("update_subtitle_item", `移动独立字幕 ${sub.sub_id} 至 ${nextStart}s`, {
            sub_id: sub.sub_id,
            start_sec: nextStart,
            end_sec: Number((nextStart + span).toFixed(2)),
          }),
        ],
        `拖动调整独立字幕 ${sub.sub_id}`
      );
    };
    window.addEventListener("mouseup", onUp);
  };

  const handleQuickAddSubItem = async () => {
    const startAt = Number(Math.max(0, playheadSec).toFixed(2));
    const endAt = Number(Math.min(Math.max(totalDuration, startAt + 3.0), startAt + 3.2).toFixed(2));
    await onApplyActions(
      [
        makeAction("add_subtitle_item", `在 ${startAt}s 添加独立跨镜字幕`, {
          text: "双击或右侧编辑这条跨镜字幕",
          start_sec: startAt,
          end_sec: endAt,
        }),
      ],
      `在播放头插入独立字幕`
    );
  };

  // 工具栏操作
  const handleSplit = async () => {
    if (!selectedClip) return;
    let offset = (selectedClip.out_sec - selectedClip.in_sec) / 2;
    if (playheadSec > selectedClip.startSec + 0.35 && playheadSec < selectedClip.endSec - 0.35) {
      offset = (playheadSec - selectedClip.startSec) * (selectedClip.speed || 1);
    }
    await onApplyActions(
      [
        makeAction("split_clip", `分割镜头 ${selectedClip.clip_id}`, {
          clip_id: selectedClip.clip_id,
          split_offset_sec: Number(offset.toFixed(2)),
        }),
      ],
      `手动分割镜头 ${selectedClip.clip_id}`
    );
  };

  const handleToggleLock = async () => {
    if (selectedType === "pip" && selectedPip) {
      await onApplyActions(
        [
          makeAction("toggle_lock", `${selectedPip.locked ? "解锁" : "锁定"}画中画 ${selectedPip.pip_id}`, {
            pip_id: selectedPip.pip_id,
            locked: !selectedPip.locked,
          }),
        ],
        `切换画中画 ${selectedPip.pip_id} 锁定`
      );
      return;
    }
    if (!selectedClip) return;
    await onApplyActions(
      [
        makeAction("toggle_lock", `${selectedClip.locked ? "解锁" : "锁定"}镜头 ${selectedClip.clip_id}`, {
          clip_id: selectedClip.clip_id,
          locked: !selectedClip.locked,
        }),
      ],
      `切换镜头 ${selectedClip.clip_id} 锁定`
    );
  };

  const handleDeleteSelected = async () => {
    if (selectedType === "subtitle" && selectedSubItem) {
      await onApplyActions(
        [makeAction("remove_subtitle_item", `删除独立字幕 ${selectedSubItem.sub_id}`, { sub_id: selectedSubItem.sub_id })],
        `手动删除独立字幕 ${selectedSubItem.sub_id}`
      );
      onSelectEntity("", "");
      return;
    }
    if (selectedType === "pip" && selectedPip) {
      await onApplyActions(
        [makeAction("remove_pip", `删除画中画 ${selectedPip.pip_id}`, { pip_id: selectedPip.pip_id })],
        `手动删除画中画 ${selectedPip.pip_id}`
      );
      onSelectEntity("", "");
      return;
    }
    if (!selectedClip) return;
    await onApplyActions(
      [makeAction("remove_clip", `删除主轨镜头 ${selectedClip.clip_id}`, { clip_id: selectedClip.clip_id })],
      `手动删除镜头 ${selectedClip.clip_id}`
    );
    onSelectEntity("", "");
  };

  const handleMoveOrder = async (dir: -1 | 1) => {
    if (!selectedClip) return;
    const idx = selectedClip.index;
    const targetIdx = idx + dir;
    if (targetIdx < 0 || targetIdx >= computedClips.length) return;
    const ids = computedClips.map((c) => c.clip_id);
    const [moved] = ids.splice(idx, 1);
    ids.splice(targetIdx, 0, moved);
    await onApplyActions(
      [makeAction("reorder_clips", `移动镜头 ${moved} 顺序`, { clip_ids: ids })],
      `手动调整镜头 ${moved} 顺序`
    );
  };

  const handleQuickInsertPip = async () => {
    if (!computedClips.length) {
      notify("请先向主轨添加视频片段");
      return;
    }
    const candidateAsset =
      (selectedType === "asset" && project.assets.find((a) => a.asset_id === selectedId)) ||
      project.assets.find((a) => !a.excluded) ||
      project.assets[0];
    if (!candidateAsset) {
      notify("素材库为空，请先导入视频素材");
      return;
    }
    const startAt = Number(Math.min(playheadSec, Math.max(0, totalDuration - 0.8)).toFixed(2));
    await onApplyActions(
      [
        makeAction("add_pip", `在 ${startAt}s 插入画中画「${candidateAsset.filename}」`, {
          asset_id: candidateAsset.asset_id,
          timeline_start_sec: startAt,
          duration_sec: Math.min(2.8, candidateAsset.duration_sec),
          scale: 0.34,
        }),
      ],
      `在播放头插入画中画 ${candidateAsset.filename}`
    );
  };

  const handleSelectTransition = async (tType: string) => {
    if (!transPopover) return;
    const targetId = applyAllSeams ? "ALL" : transPopover.clipId;
    const tLabel = TRANSITION_META[tType]?.label || tType;
    setTransPopover(null);
    await onApplyActions(
      [
        makeAction(
          "set_transition",
          applyAllSeams ? `全片接缝统一设为「${tLabel}」` : `镜头 ${targetId} 后接缝设为「${tLabel}」`,
          {
            clip_id: targetId,
            transition: tType,
            duration: transPopover.currentDur,
          }
        ),
      ],
      `设置转场为 ${tLabel}`
    );
  };

  // 生成时间标尺刻度
  const rulerTicks = useMemo(() => {
    const step = pxPerSec >= 80 ? 1 : pxPerSec >= 48 ? 2 : 5;
    const maxSec = Math.ceil(totalDuration + 4);
    const list: number[] = [];
    for (let s = 0; s <= maxSec; s += step) list.push(s);
    return list;
  }, [totalDuration, pxPerSec]);

  return (
    <section className="tl-panel">
      {/* 时间轴顶部工具栏 */}
      <div className="tl-toolbar">
        <div style={{ display: "flex", alignItems: "center", gap: 6, overflowX: "auto" }}>
          <button className="btn btn-sm" disabled={!selectedClip} onClick={handleSplit} title="在播放头或片段中点切开">
            ✂ 分割
          </button>
          <button
            className="btn btn-sm"
            disabled={!selectedClip && !selectedPip}
            onClick={handleToggleLock}
            title="锁定后 AI 重排不会篡改该镜头"
          >
            {(selectedPip ? selectedPip.locked : selectedClip?.locked) ? "🔓 解锁" : "🔒 锁定"}
          </button>

          {selectedClip && selectedType !== "pip" && (
            <select
              className="select"
              style={{ width: 86, padding: "3px 6px", fontSize: 11.5 }}
              value={String(selectedClip.speed || 1)}
              onChange={(e) =>
                onApplyActions(
                  [
                    makeAction("set_speed", `调整 ${selectedClip.clip_id} 倍速为 ${e.target.value}x`, {
                      clip_id: selectedClip.clip_id,
                      speed: Number(e.target.value),
                    }),
                  ],
                  `手动调整 ${selectedClip.clip_id} 倍速`
                )
              }
            >
              <option value="0.75">0.75x 慢镜</option>
              <option value="1">1.0x 原速</option>
              <option value="1.25">1.25x 轻快</option>
              <option value="1.5">1.5x 快剪</option>
              <option value="2">2.0x 极速</option>
            </select>
          )}

          <button
            className="btn btn-sm"
            disabled={!selectedClip || selectedClip.index === 0}
            onClick={() => handleMoveOrder(-1)}
            title="向前移动一段"
          >
            ⬅ 前移
          </button>
          <button
            className="btn btn-sm"
            disabled={!selectedClip || selectedClip.index >= computedClips.length - 1}
            onClick={() => handleMoveOrder(1)}
            title="向后移动一段"
          >
            后移 ➡
          </button>

          <button
            className="btn btn-sm"
            style={{ borderColor: "rgba(139, 92, 246, 0.5)", color: "var(--pip-color)" }}
            disabled={computedClips.length === 0}
            onClick={handleQuickInsertPip}
          >
            🖼️ ＋画中画
          </button>

          <button
            className="btn btn-sm"
            style={{ borderColor: "rgba(14, 165, 233, 0.5)", color: "var(--sub-color)" }}
            disabled={computedClips.length === 0}
            onClick={handleQuickAddSubItem}
          >
            💬 ＋独立字幕
          </button>

          {selectedSubItem && (
            <select
              className="select"
              style={{ width: 90, padding: "3px 6px", fontSize: 11.5 }}
              value={selectedSubItem.position || "bottom"}
              onChange={(e) =>
                onApplyActions(
                  [
                    makeAction("update_subtitle_item", `独立字幕移至 ${e.target.value}`, {
                      sub_id: selectedSubItem.sub_id,
                      position: e.target.value,
                    }),
                  ],
                  `修改独立字幕位置`
                )
              }
            >
              <option value="bottom">底部字幕</option>
              <option value="top">顶部标签</option>
              <option value="center">画面居中</option>
              {selectedSubItem.position === "custom" && <option value="custom">自由拖拽</option>}
            </select>
          )}

          {/* 选中画中画时的专属方位与尺寸快捷调节器 */}
          {selectedPip && (
            <div style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
              <select
                className="select"
                style={{ width: 92, padding: "3px 6px", fontSize: 11.5 }}
                value={selectedPip.position}
                onChange={(e) =>
                  onApplyActions(
                    [
                      makeAction("update_pip", `画中画移至 ${e.target.value}`, {
                        pip_id: selectedPip.pip_id,
                        position: e.target.value,
                      }),
                    ],
                    `修改画中画方位`
                  )
                }
              >
                <option value="top-right">右上角</option>
                <option value="bottom-right">右下角</option>
                <option value="top-left">左上角</option>
                <option value="bottom-left">左下角</option>
                <option value="center">画面居中</option>
                {selectedPip.position === "custom" && <option value="custom">自由拖拽位置</option>}
              </select>
              <button
                className="btn btn-sm"
                title="上移一层画中画子轨（叠在更上方）"
                onClick={() =>
                  onApplyActions(
                    [
                      makeAction("update_pip", `画中画 ${selectedPip.pip_id} 上移至更高层级`, {
                        pip_id: selectedPip.pip_id,
                        track_index: (selectedPip.track_index ?? 0) + 1,
                        z_index: (selectedPip.z_index ?? 1) + 1,
                      }),
                    ],
                    `上移画中画层级`
                  )
                }
              >
                ⬆ 层级
              </button>
              <select
                className="select"
                style={{ width: 78, padding: "3px 6px", fontSize: 11.5 }}
                value={String(selectedPip.scale)}
                onChange={(e) =>
                  onApplyActions(
                    [
                      makeAction("update_pip", `画中画大小设为 ${e.target.value}`, {
                        pip_id: selectedPip.pip_id,
                        scale: Number(e.target.value),
                      }),
                    ],
                    `修改画中画缩放比例`
                  )
                }
              >
                <option value="0.26">小窗 26%</option>
                <option value="0.34">标准 34%</option>
                <option value="0.46">大窗 46%</option>
              </select>
            </div>
          )}

          <button
            className="btn btn-sm btn-danger"
            disabled={!selectedClip && !selectedPip && !selectedSubItem}
            onClick={handleDeleteSelected}
          >
            🗑 删除
          </button>
        </div>

        {/* 右侧轨道缩放滑块 */}
        <div style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 11.5, color: "var(--text-sub)", flexShrink: 0 }}>
          <span>🔍</span>
          <input
            type="range"
            min={36}
            max={120}
            value={pxPerSec}
            onChange={(e) => setPxPerSec(Number(e.target.value))}
            style={{ width: 78 }}
          />
        </div>
      </div>

      {/* 多轨时间轴主体网格（画中画轨与字幕轨均按需自动增轨） */}
      <div className="tl-grid" style={{ overflowY: pipLaneCount > 1 || subLaneCount > 1 ? "auto" : "hidden" }}>
        <div className="tl-track-labels">
          {pipLanes.map((laneIdx) => (
            <div key={`lbl_pip_${laneIdx}`} className="tl-label-cell row-pip">
              🖼️ 画中画{pipLaneCount > 1 ? ` ${laneIdx + 1}` : ""}
            </div>
          ))}
          <div className="tl-label-cell row-vid">🎬 视频主轨</div>
          {subLanes.map((sIdx) => (
            <div key={`lbl_sub_${sIdx}`} className="tl-label-cell row-sub">
              💬 字幕{subLaneCount > 1 ? ` ${sIdx + 1}` : "轨"}
            </div>
          ))}
          <div className="tl-label-cell row-aud">🎵 音频轨</div>
        </div>

        <div className="tl-scroll-area" ref={scrollAreaRef}>
          <div className="tl-stage" style={{ width: stageWidthPx }}>
            {/* 顶部时间刻度尺（含音乐卡点鼓点高亮标记） */}
            <div className="tl-ruler" onMouseDown={handleRulerMouseDown}>
              {rulerTicks.map((s) => (
                <div key={s} className="tl-tick" style={{ left: s * pxPerSec }}>
                  {s}s
                </div>
              ))}
              {(project.beat_times_sec || [])
                .filter((bt) => bt <= totalDuration + 2)
                .map((bt, idx) => (
                  <div
                    key={`beat_${idx}`}
                    title={`节拍鼓点 ${bt}s`}
                    style={{
                      position: "absolute",
                      left: bt * pxPerSec - 3,
                      bottom: 2,
                      width: 6,
                      height: 6,
                      borderRadius: "50%",
                      background: "#F59E0B",
                      boxShadow: "0 0 6px rgba(245, 158, 11, 0.75)",
                      pointerEvents: "none",
                    }}
                  />
                ))}
            </div>

            {/* 红色播放头指针 */}
            <div className="tl-playhead" style={{ left: playheadSec * pxPerSec }} />

            {/* 轨道 1..N：动态画中画多子轨（支持同屏叠加不同区域） */}
            {pipLanes.map((laneIdx) => (
              <div key={`row_pip_${laneIdx}`} className="tl-row row-pip">
                {(project.pip_clips || [])
                  .filter((p) => (p.track_index ?? 0) === laneIdx)
                  .map((pip) => {
                    const dur = Math.max(0.4, pip.effective_duration || (pip.out_sec - pip.in_sec) / (pip.speed || 1));
                    const isSel = selectedType === "pip" && selectedId === pip.pip_id;
                    return (
                      <div
                        key={pip.pip_id}
                        className={`tl-pip ${isSel ? "selected" : ""}`}
                        style={{
                          left: pip.timeline_start_sec * pxPerSec,
                          width: Math.max(44, dur * pxPerSec),
                        }}
                        title={`画中画轨 ${laneIdx + 1}：${pip.label || pip.pip_id}（按住左右拖动调整出现时刻，监视器内可自由拖动位置）`}
                        onMouseDown={(e) => handlePipDrag(pip, e)}
                        onClick={(e) => {
                          e.stopPropagation();
                          onSelectEntity("pip", pip.pip_id, `在时间轴选中画中画 ${pip.pip_id}`);
                        }}
                      >
                        <span>
                          {pip.locked ? "🔒 " : "🖼️ "}
                          {pip.label || pip.pip_id}
                        </span>
                        <span style={{ opacity: 0.85, fontSize: 10 }}>
                          {pip.position === "custom" ? "自由位置" : pip.position}
                        </span>
                      </div>
                    );
                  })}
              </div>
            ))}

            {/* 轨道 2：视频主轨（含左右裁剪把手 + 接缝处可点选转场图标） */}
            <div
              className="tl-row row-vid"
              onClick={(e) => {
                if (e.target === e.currentTarget) seekFromClientX(e.clientX, true);
              }}
            >
              {computedClips.map((clip, idx) => {
                const asset = project.assets.find((a) => a.asset_id === clip.asset_id);
                const thumb = clip.thumb_url || asset?.thumb_url || "";
                const isSel = selectedType === "clip" && selectedId === clip.clip_id;
                const widthPx = Math.max(46, clip.effective_duration * pxPerSec - 2);
                const tType = clip.transition || "cut";
                const tMeta = TRANSITION_META[tType] || TRANSITION_META.cut;

                return (
                  <React.Fragment key={clip.clip_id}>
                    <div
                      className={`tl-clip ${isSel ? "selected" : ""}`}
                      style={{
                        left: clip.startSec * pxPerSec,
                        width: widthPx,
                        backgroundImage: thumb ? `url(${thumb})` : undefined,
                      }}
                      title={clip.reason ? `入选理由：${clip.reason}` : clip.clip_id}
                      onClick={(e) => {
                        e.stopPropagation();
                        onSelectEntity("clip", clip.clip_id, `在主轨选中了第 ${idx + 1} 镜 (${clip.clip_id})`);
                        onPlayheadChange(Number((clip.startSec + 0.02).toFixed(2)));
                      }}
                    >
                      <div className="tl-clip-scrim" />
                      <div
                        className="tl-trim-handle left"
                        title="拖拽左边缘裁剪入点"
                        onMouseDown={(e) => handleTrimDrag(clip, "left", e)}
                      />
                      <div
                        className="tl-trim-handle right"
                        title="拖拽右边缘裁剪出点"
                        onMouseDown={(e) => handleTrimDrag(clip, "right", e)}
                      />

                      <div
                        style={{
                          position: "relative",
                          zIndex: 2,
                          display: "flex",
                          justifyContent: "space-between",
                          alignItems: "center",
                          gap: 4,
                        }}
                      >
                        <strong
                          style={{
                            overflow: "hidden",
                            textOverflow: "ellipsis",
                            whiteSpace: "nowrap",
                            fontSize: 11,
                          }}
                        >
                          {clip.locked ? "🔒 " : ""}#{idx + 1} {clip.asset_name || asset?.filename || clip.clip_id}
                        </strong>
                        {clip.speed !== 1 && (
                          <span
                            style={{
                              background: "rgba(245, 158, 11, 0.85)",
                              color: "#FFF",
                              padding: "0 4px",
                              borderRadius: 4,
                              fontSize: 9.5,
                              flexShrink: 0,
                            }}
                          >
                            {clip.speed}x
                          </span>
                        )}
                      </div>

                      <div
                        style={{
                          position: "relative",
                          zIndex: 2,
                          display: "flex",
                          justifyContent: "space-between",
                          fontSize: 10,
                          color: "rgba(255,255,255,0.84)",
                        }}
                      >
                        <span>{clip.shot_scale || clip.narrative_role || "镜头"}</span>
                        <span>{clip.effective_duration.toFixed(1)}s</span>
                      </div>
                    </div>

                    {/* 相邻两个主轨片段接缝处：直接点选转场图标 */}
                    {idx < computedClips.length - 1 && (
                      <button
                        className={`tl-trans-icon ${tType !== "cut" && tType !== "none" ? "active" : ""}`}
                        style={{ left: clip.endSec * pxPerSec }}
                        title={`点击切换转场（当前：${tMeta.label}）`}
                        onClick={(e) => {
                          e.stopPropagation();
                          const rect = (e.currentTarget as HTMLElement).getBoundingClientRect();
                          setTransPopover({
                            clipId: clip.clip_id,
                            currentType: tType === "none" ? "cut" : tType,
                            currentDur: clip.transition_duration || 0.45,
                            x: Math.min(window.innerWidth - 250, Math.max(12, rect.left - 96)),
                            y: Math.max(60, rect.top - 210),
                          });
                        }}
                      >
                        {tMeta.icon}
                      </button>
                    )}
                  </React.Fragment>
                );
              })}
            </div>

            {/* 轨道 3..M：可叠加独立多字幕轨（轨 0 同时兼容主轨绑定字幕） */}
            {subLanes.map((sIdx) => (
              <div key={`row_sub_${sIdx}`} className="tl-row row-sub">
                {sIdx === 0 &&
                  computedClips
                    .filter((c) => Boolean(c.subtitle_text))
                    .map((c) => (
                      <div
                        key={`sub_${c.clip_id}`}
                        className="tl-sub"
                        style={{
                          left: c.startSec * pxPerSec,
                          width: Math.max(36, c.effective_duration * pxPerSec - 3),
                        }}
                        title={c.subtitle_text}
                        onClick={() => {
                          onSelectEntity("subtitle", c.clip_id, `点击了镜头 ${c.clip_id} 的字幕块`);
                          onPlayheadChange(Number((c.startSec + 0.05).toFixed(2)));
                        }}
                      >
                        💬 {c.subtitle_text}
                      </div>
                    ))}
                {(project.subtitles || [])
                  .filter((s) => (s.track_index ?? 0) === sIdx)
                  .map((sub) => {
                    const isSel = selectedType === "subtitle" && selectedId === sub.sub_id;
                    return (
                      <div
                        key={sub.sub_id}
                        className="tl-sub"
                        style={{
                          left: sub.start_sec * pxPerSec,
                          width: Math.max(44, (sub.end_sec - sub.start_sec) * pxPerSec - 2),
                          borderWidth: isSel ? 2 : 1,
                          fontWeight: isSel ? 700 : 500,
                        }}
                        title={`独立字幕轨 ${sIdx + 1}：${sub.text}（按住左右拖动改时间，监视器内可拖动位置）`}
                        onMouseDown={(e) => handleSubItemDrag(sub, e)}
                        onClick={(e) => {
                          e.stopPropagation();
                          onSelectEntity("subtitle", sub.sub_id, `选中独立字幕 ${sub.sub_id}`);
                          onPlayheadChange(Number((sub.start_sec + 0.05).toFixed(2)));
                        }}
                      >
                        ✨ {sub.text}
                      </div>
                    );
                  })}
              </div>
            ))}

            {/* 轨道 4：音频与 BGM 轨 */}
            <div className="tl-row row-aud">
              {totalDuration > 0 && (
                <div className="tl-aud" style={{ width: Math.max(80, totalDuration * pxPerSec) }}>
                  <span>
                    🎵 {project.bgm_url ? "自定义 BGM 音轨" : "轻音乐 BGM"}
                    {project.keep_original_audio ?? true ? " ＋ 实拍原声保留" : "（原声已静音）"}
                  </span>
                  <span style={{ fontSize: 10, opacity: 0.85 }}>
                    {project.bgm_ducking ?? true ? "人声闪避开启" : "恒定音量"}
                  </span>
                </div>
              )}
            </div>
          </div>
        </div>
      </div>

      {/* 镜头接缝转场点选浮动面板 */}
      {transPopover && (
        <div
          className="modal-backdrop"
          style={{ background: "transparent" }}
          onClick={() => setTransPopover(null)}
        >
          <div
            className="trans-popover"
            style={{ left: transPopover.x, top: transPopover.y }}
            onClick={(e) => e.stopPropagation()}
          >
            <div style={{ fontWeight: 700, fontSize: 12, marginBottom: 8 }}>✨ 选择镜头接缝转场</div>
            <div style={{ display: "grid", gap: 5 }}>
              {(["cut", "fade", "fadeblack", "slide"] as const).map((tKey) => {
                const m = TRANSITION_META[tKey];
                const active = transPopover.currentType === tKey;
                return (
                  <button
                    key={tKey}
                    className={`btn btn-sm ${active ? "btn-primary" : ""}`}
                    style={{ justifyContent: "flex-start" }}
                    onClick={() => handleSelectTransition(tKey)}
                  >
                    <span>{m.icon}</span>
                    <span>{m.label}</span>
                  </button>
                );
              })}
            </div>

            <div style={{ marginTop: 8, paddingTop: 8, borderTop: "1px solid var(--border)", display: "grid", gap: 6 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", fontSize: 11 }}>
                <span>过渡时长：{transPopover.currentDur}s</span>
                <div style={{ display: "flex", gap: 4 }}>
                  {[0.35, 0.5, 0.8].map((d) => (
                    <button
                      key={d}
                      className={`btn btn-sm ${transPopover.currentDur === d ? "btn-primary" : ""}`}
                      style={{ padding: "1px 6px", fontSize: 10.5 }}
                      onClick={() => setTransPopover({ ...transPopover, currentDur: d })}
                    >
                      {d}s
                    </button>
                  ))}
                </div>
              </div>
              <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 11, cursor: "pointer" }}>
                <input
                  type="checkbox"
                  checked={applyAllSeams}
                  onChange={(e) => setApplyAllSeams(e.target.checked)}
                />
                <span>同步应用到全片所有接缝</span>
              </label>
            </div>
          </div>
        </div>
      )}
    </section>
  );
};
